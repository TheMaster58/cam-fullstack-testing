from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select

from app.audit import record
from app.auth.deps import Admin, CurrentUser, Db
from app.models import Product, Service, TestSuite
from app.routers.common import In, Name, Out, Slug, add_unique, find, in_use

router = APIRouter(prefix="/products", tags=["products"])


class ProductUpdate(In):
    name: Name
    description: str = ""


class ProductIn(ProductUpdate):
    slug: Slug


class ProductOut(Out):
    id: UUID
    slug: str
    name: str
    description: str


@router.get("")
async def list_products(user: CurrentUser, db: Db) -> list[ProductOut]:
    rows = await db.scalars(select(Product).order_by(Product.name))
    return [ProductOut.model_validate(row) for row in rows]


@router.post("", status_code=201)
async def create_product(body: ProductIn, admin: Admin, db: Db) -> ProductOut:
    row = Product(**body.model_dump())
    record(db, admin, "created", "product", body.slug)
    await add_unique(db, row, f"Product '{body.slug}'")
    return ProductOut.model_validate(row)


@router.get("/{product_id}")
async def get_product(product_id: UUID, user: CurrentUser, db: Db) -> ProductOut:
    return ProductOut.model_validate(await find(db, Product, product_id, "Product"))


@router.put("/{product_id}")
async def update_product(product_id: UUID, body: ProductUpdate, admin: Admin, db: Db) -> ProductOut:
    row = await find(db, Product, product_id, "Product")
    row.name, row.description = body.name, body.description
    record(db, admin, "changed", "product", row.slug)
    await db.commit()
    return ProductOut.model_validate(row)


@router.delete("/{product_id}", status_code=204)
async def delete_product(product_id: UUID, admin: Admin, db: Db) -> None:
    row = await find(db, Product, product_id, "Product")
    services = await db.scalars(
        select(Service.name).where(Service.product_id == product_id).order_by(Service.name)
    )
    suites = await db.scalars(
        select(TestSuite.name).where(TestSuite.product_id == product_id).order_by(TestSuite.name)
    )
    if names := [*services, *(f"the suite {name}" for name in suites)]:
        raise in_use(f"Product '{row.slug}'", names)
    record(db, admin, "deleted", "product", row.slug)
    await db.delete(row)
    await db.commit()
