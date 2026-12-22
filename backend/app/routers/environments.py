from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.errors import AppError
from app.models import Environment, Product, Run, Service, ServiceEnvironment, TestSuite
from app.routers.common import In, Name, Out, Slug, add_unique, find, in_use

router = APIRouter(prefix="/environments", tags=["environments"])
Color = Literal["gray", "blue", "teal", "green", "yellow", "orange", "red", "grape"]


class EnvironmentUpdate(In):
    name: Name
    is_production: bool = False
    color: Color = "gray"


class EnvironmentIn(EnvironmentUpdate):
    slug: Slug


class EnvironmentOut(Out):
    id: UUID
    slug: str
    name: str
    is_production: bool
    color: Color


class OrderIn(In):
    ids: list[UUID]


@router.get("")
async def list_environments(user: CurrentUser, db: Db) -> list[EnvironmentOut]:
    rows = await db.scalars(select(Environment).order_by(Environment.sort_order, Environment.slug))
    return [EnvironmentOut.model_validate(row) for row in rows]


@router.post("", status_code=201)
async def create_environment(body: EnvironmentIn, admin: Admin, db: Db) -> EnvironmentOut:
    last = await db.scalar(select(func.max(Environment.sort_order)))
    row = Environment(**body.model_dump(), sort_order=(last or 0) + 1)
    record(db, admin, "created", "environment", body.slug)
    await add_unique(db, row, f"Environment '{body.slug}'")
    return EnvironmentOut.model_validate(row)


@router.put("/order", status_code=204)
async def order_environments(body: OrderIn, admin: Admin, db: Db) -> None:
    rows = {row.id: row for row in await db.scalars(select(Environment).with_for_update())}
    if sorted(body.ids) != sorted(rows):
        raise AppError(409, "outdated", "The environments have changed. Reload the page and try again.")
    for position, id in enumerate(body.ids, start=1):
        rows[id].sort_order = position
    record(db, admin, "changed", "environment", "all", "their order")
    await db.commit()


@router.put("/{environment_id}")
async def update_environment(
    environment_id: UUID, body: EnvironmentUpdate, admin: Admin, db: Db
) -> EnvironmentOut:
    row = await find(db, Environment, environment_id, "Environment")
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    record(db, admin, "changed", "environment", row.slug)
    await db.commit()
    return EnvironmentOut.model_validate(row)


@router.delete("/{environment_id}", status_code=204)
async def delete_environment(environment_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Environment, environment_id, "Environment")
    users = await db.execute(
        select(Product.slug, Service.name)
        .join(Service, Service.product_id == Product.id)
        .join(ServiceEnvironment, ServiceEnvironment.service_id == Service.id)
        .where(ServiceEnvironment.environment_id == environment_id)
        .order_by(Product.slug, Service.name)
    )
    if names := [f"{product}/{service}" for product, service in users]:
        raise in_use(f"Environment '{row.slug}'", names)
    if runs := await db.scalar(select(func.count()).where(Run.environment_id == environment_id)):
        raise in_use(f"Environment '{row.slug}'", [f"{runs} runs"])
    suites = await db.scalars(
        select(TestSuite.name).where(TestSuite.default_environment_id == environment_id)
    )
    if names := [f"the suite {name}" for name in suites]:
        raise in_use(f"Environment '{row.slug}'", names)
    record(db, admin, "deleted", "environment", row.slug)
    await db.delete(row)
    await db.commit()
