from __future__ import annotations

import re
import ssl
from typing import Annotated, Self
from urllib.parse import urlsplit
from uuid import UUID

import cam
import httpx
from fastapi import APIRouter, Request
from pydantic import AfterValidator, BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.errors import AppError
from app.models import AuthType, Environment, Product, Service, ServiceEnvironment, ServiceKind
from app.routers.common import In, Out, Slug, add_unique, find
from app.tokens import ClientCredentials, TokenError, fetch_token

router = APIRouter(tags=["services"])

_RESERVED = {"PATH", "HOME", "PRODUCT", "NODE_OPTIONS", "NODE_PATH"}
_SECRET_NAME = re.compile(r"(PASSWORD|PASSWD|SECRET|TOKEN|KEY)$")


def _address(value: str) -> str:
    try:
        url = urlsplit(value)
        valid = url.scheme in ("http", "https") and url.hostname and (url.port or True)
    except ValueError:
        valid = False
    if not valid or url.username or url.password or url.query or url.fragment or not value.isprintable():
        raise ValueError("must look like https://host/path, without a login, '?' or '#'")
    return value.rstrip("/")


Address = Annotated[str, AfterValidator(_address)]


class ServiceIn(In):
    name: Slug
    kind: ServiceKind


class SettingsIn(In):
    """How to reach a service in one environment. Secrets are given by name."""

    base_url: Address
    auth_type: AuthType = AuthType.none
    token_url: Address | None = None
    client_id: str | None = None
    auth_secret: str | None = None
    scope: str | None = None
    token_ttl_override_s: int | None = Field(None, gt=0)
    env: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True

    @model_validator(mode="after")
    def _complete(self) -> Self:
        needed = {
            AuthType.none: [],
            AuthType.client_credentials: ["token_url", "client_id", "auth_secret"],
            AuthType.static_bearer: ["auth_secret"],
            AuthType.ui_login: [],
        }[self.auth_type]
        if missing := [name for name in needed if not getattr(self, name)]:
            raise ValueError(f"{self.auth_type} also needs {', '.join(missing)}")
        if self.auth_type == AuthType.ui_login and not {"UI_USER", "UI_PASSWORD"} <= self.env.keys():
            raise ValueError("ui_login needs the variables UI_USER, UI_PASSWORD")
        for name in ("token_url", "client_id", "auth_secret", "scope"):
            if name not in needed and not (name == "scope" and needed[:1] == ["token_url"]):
                setattr(self, name, None)  # left over from another auth type
        for name, value in self.env.items():
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
                raise ValueError(f"variable {name}: use capital letters, digits and '_'")
            if name in _RESERVED or name.startswith(("CFT_", "PLAYWRIGHT_")):
                raise ValueError(f"variable {name} is reserved")
            if _SECRET_NAME.search(name) and not cam.secrets.find_placeholders(value):
                raise ValueError(f"variable {name}: save the value as a secret and write ${{secret:NAME}}")
        return self


class SettingsOut(Out):
    environment_id: UUID
    base_url: str
    auth_type: AuthType
    token_url: str | None
    client_id: str | None
    auth_secret: str | None
    scope: str | None
    token_ttl_override_s: int | None
    env: dict[str, str]
    enabled: bool


class ServiceOut(BaseModel):
    id: UUID
    name: str
    kind: ServiceKind
    environments: list[SettingsOut]


class TestResult(BaseModel):
    ok: bool
    message: str


@router.get("/products/{product_id}/services")
async def list_services(product_id: UUID, user: CurrentUser, db: Db) -> list[ServiceOut]:
    await find(db, Product, product_id, "Product")
    services = (
        await db.scalars(select(Service).where(Service.product_id == product_id).order_by(Service.name))
    ).all()
    settings = (
        await db.scalars(
            select(ServiceEnvironment).where(ServiceEnvironment.service_id.in_([s.id for s in services]))
        )
    ).all()
    return [
        ServiceOut(
            id=service.id,
            name=service.name,
            kind=service.kind,
            environments=[SettingsOut.model_validate(s) for s in settings if s.service_id == service.id],
        )
        for service in services
    ]


@router.post("/products/{product_id}/services", status_code=201)
async def create_service(product_id: UUID, body: ServiceIn, admin: Admin, db: Db) -> ServiceOut:
    product = await find(db, Product, product_id, "Product")
    row = Service(product_id=product_id, name=body.name, kind=body.kind)
    record(db, admin, "created", "service", f"{product.slug}/{body.name}")
    await add_unique(db, row, f"Service '{body.name}'")
    return ServiceOut(id=row.id, name=row.name, kind=row.kind, environments=[])


@router.delete("/services/{service_id}", status_code=204)
async def delete_service(service_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Service, service_id, "Service")
    record(db, admin, "deleted", "service", await _full_name(db, row))
    await db.delete(row)
    await db.commit()


@router.put("/services/{service_id}/environments/{environment_id}")
async def set_settings(
    service_id: UUID, environment_id: UUID, body: SettingsIn, request: Request, admin: Admin, db: Db
) -> SettingsOut:
    service = await find(db, Service, service_id, "Service")
    environment = await find(db, Environment, environment_id, "Environment")
    known = {s.name for s in await request.app.state.secrets.list_names(db)}
    used = cam.secrets.find_placeholders(body.env) | ({body.auth_secret} if body.auth_secret else set())
    if missing := sorted(used - known):
        raise AppError(422, "unknown_secret", f"There is no secret named {', '.join(missing)}")
    row = await _settings(db, service_id, environment_id)
    if row is None:
        row = ServiceEnvironment(service_id=service_id, environment_id=environment_id)
        db.add(row)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    record(db, admin, "changed", "service", await _full_name(db, service), f"in {environment.slug}")
    await db.commit()
    return SettingsOut.model_validate(row)


@router.delete("/services/{service_id}/environments/{environment_id}", status_code=204)
async def delete_settings(service_id: UUID, environment_id: UUID, admin: Admin, db: Db) -> None:
    row = await _existing_settings(db, service_id, environment_id)
    service = await find(db, Service, service_id, "Service")
    environment = await find(db, Environment, environment_id, "Environment")
    where = f"removed from {environment.slug}"
    record(db, admin, "changed", "service", await _full_name(db, service), where)
    await db.delete(row)
    await db.commit()


@router.post("/services/{service_id}/environments/{environment_id}/test")
async def test_connection(
    service_id: UUID, environment_id: UUID, request: Request, admin: Admin, db: Db
) -> TestResult:
    """Gets a token if the service needs one, then asks for its base address."""
    row = await _existing_settings(db, service_id, environment_id)
    secret = await request.app.state.secrets.get(db, row.auth_secret) if row.auth_secret else ""
    await db.close()  # nothing below needs the database
    http: httpx.AsyncClient = request.app.state.services_http
    headers = {}
    got_token = ""
    if row.auth_type == AuthType.client_credentials:
        login = ClientCredentials(row.token_url or "", row.client_id or "", secret, row.scope)
        try:
            token = await fetch_token(http, login)
        except TokenError as exc:
            return TestResult(ok=False, message=f"No token: {exc}.")
        headers["Authorization"], got_token = f"Bearer {token.value}", "Got a token. "
    elif row.auth_type == AuthType.static_bearer:
        headers["Authorization"] = f"Bearer {secret}"
    try:
        response = await http.get(row.base_url, headers=headers)
    except httpx.TimeoutException:
        return TestResult(ok=False, message=f"{got_token}The service did not answer within 10 seconds.")
    except httpx.HTTPError as exc:
        return TestResult(ok=False, message=got_token + _why_unreachable(exc))
    status = response.status_code
    if headers and status in (401, 403):
        return TestResult(ok=False, message=f"{got_token}The service refused the token (status {status}).")
    return TestResult(ok=status < 500, message=f"{got_token}The service answered with status {status}.")


def _why_unreachable(exc: BaseException) -> str:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "The service's certificate is not trusted."
        cause = cause.__cause__ or cause.__context__
    return "The service cannot be reached. Check the address and the network."


async def _full_name(db: AsyncSession, service: Service) -> str:
    product = await db.get_one(Product, service.product_id)
    return f"{product.slug}/{service.name}"


async def _settings(db: AsyncSession, service_id: UUID, environment_id: UUID) -> ServiceEnvironment | None:
    row: ServiceEnvironment | None = await db.scalar(
        select(ServiceEnvironment).where(
            ServiceEnvironment.service_id == service_id, ServiceEnvironment.environment_id == environment_id
        )
    )
    return row


async def _existing_settings(db: AsyncSession, service_id: UUID, environment_id: UUID) -> ServiceEnvironment:
    row = await _settings(db, service_id, environment_id)
    if row is None:
        raise AppError(404, "not_found", "The service is not set up for this environment")
    return row
