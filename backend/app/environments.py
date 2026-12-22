"""What tests need to know about a product's services in one environment."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

import cam
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError
from app.models import AuthType, Environment, Product, Service, ServiceEnvironment, ServiceKind


@dataclass(frozen=True)
class ResolvedService:
    """Contains no secrets, so it can be passed on to tests and agents."""

    name: str
    kind: ServiceKind
    base_url: str | None
    auth_type: AuthType
    service_env_id: UUID | None
    problem: str | None = None  # why it cannot be used in this environment


async def resolve_services(
    session: AsyncSession, product_id: UUID, environment_id: UUID
) -> list[ResolvedService]:
    """All services of the product. Tests that do not need an unusable one can still run.

    Raises AppError if none can be used.
    """
    environment = await session.get_one(Environment, environment_id)
    rows = await session.execute(
        select(Service, ServiceEnvironment)
        .outerjoin(
            ServiceEnvironment,
            (ServiceEnvironment.service_id == Service.id)
            & (ServiceEnvironment.environment_id == environment_id),
        )
        .where(Service.product_id == product_id)
        .order_by(Service.name)
    )
    services = []
    for service, settings in rows:
        if settings is None or not settings.enabled:
            state = "not set up" if settings is None else "switched off"
            problem = f"{service.name} is {state} for {environment.slug}"
            services.append(ResolvedService(service.name, service.kind, None, AuthType.none, None, problem))
        else:
            services.append(
                ResolvedService(
                    service.name, service.kind, settings.base_url, settings.auth_type, settings.id
                )
            )
    if all(s.problem for s in services):
        reasons = "; ".join(s.problem for s in services if s.problem) or "the product has no services"
        raise AppError(422, "no_services", f"Nothing to test: {reasons}")
    return services


async def resolve_env(
    session: AsyncSession, secrets: cam.SecretBackend, product_id: UUID, environment_id: UUID
) -> dict[str, str]:
    """The variables that the services define for the tests, with secrets filled in."""
    rows = await session.execute(
        select(Service.name, ServiceEnvironment.env)
        .join(ServiceEnvironment, ServiceEnvironment.service_id == Service.id)
        .where(
            Service.product_id == product_id,
            ServiceEnvironment.environment_id == environment_id,
            ServiceEnvironment.enabled,
        )
        .order_by(Service.name)
    )
    env: dict[str, str] = {}
    origin: dict[str, str] = {}
    for service, values in rows:
        for name, value in values.items():
            if env.setdefault(name, value) != value:
                message = f"{name} has different values in {origin[name]} and {service}"
                raise AppError(422, "variable_conflict", message)
            origin.setdefault(name, service)
    resolved: dict[str, str] = await cam.secrets.resolve_placeholders(session, secrets, env)
    return resolved


async def secret_values(
    session: AsyncSession, secrets: cam.SecretBackend, product_id: UUID, environment_id: UUID
) -> list[str]:
    """Everything secret that tests of this product can come across, to remove it from what they print."""
    rows = await session.scalars(
        select(ServiceEnvironment)
        .join(Service, Service.id == ServiceEnvironment.service_id)
        .where(
            Service.product_id == product_id,
            ServiceEnvironment.environment_id == environment_id,
            ServiceEnvironment.enabled,
        )
    )
    names: set[str] = set()
    for row in rows:
        names |= cam.secrets.find_placeholders(row.env) | ({row.auth_secret} if row.auth_secret else set())
    return [await secrets.get(session, name) for name in sorted(names)]


async def secret_users(session: AsyncSession) -> dict[str, list[str]]:
    """Secret name -> where it is used, in words."""
    users: dict[str, list[str]] = defaultdict(list)
    async for name, user in _references(session):
        users[name].append(user)
    return users


async def _references(session: AsyncSession) -> AsyncIterator[tuple[str, str]]:
    rows = await session.execute(
        select(Product.slug, Service.name, Environment.slug, ServiceEnvironment)
        .join(Service, Service.product_id == Product.id)
        .join(ServiceEnvironment, ServiceEnvironment.service_id == Service.id)
        .join(Environment, Environment.id == ServiceEnvironment.environment_id)
        .order_by(Product.slug, Service.name, Environment.sort_order)
    )
    for product, service, environment, settings in rows:
        names = cam.secrets.find_placeholders(settings.env)
        if settings.auth_secret:
            names.add(settings.auth_secret)
        for name in names:
            yield name, f"{product}/{service} in {environment}"
    servers = await session.scalars(select(cam.models.McpServer).order_by(cam.models.McpServer.name))
    for server in servers:
        for name in cam.secrets.find_placeholders([server.args, server.url, server.env, server.headers]):
            yield name, f"MCP server {server.name}"
