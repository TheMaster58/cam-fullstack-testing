"""The tests of a product, as they are in GitLab. Changes happen there or through agents, not here."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app.auth.deps import CurrentUser, Db
from app.errors import AppError
from app.models import Product
from app.routers.common import find

router = APIRouter(prefix="/products/{product_id}", tags=["products"])
_MAX_SHOWN = 500_000

Ref = Annotated[str | None, Query(min_length=1, max_length=255)]


class TreeOut(BaseModel):
    ref: str
    commit_sha: str
    files: list[str]  # below the product's folder


class FileOut(BaseModel):
    path: str
    text: str | None  # None: too large, or not a text
    size: int


@router.get("/tree")
async def get_tree(product_id: UUID, request: Request, user: CurrentUser, db: Db, ref: Ref = None) -> TreeOut:
    """`ref` is a branch or commit; without it, the main branch."""
    folder = f"products/{(await find(db, Product, product_id, 'Product')).slug}/"
    ref = ref or request.app.state.settings.gitlab_default_branch
    repo = await request.app.state.repo.newest()
    sha = await repo.resolve(ref)
    files = [path.removeprefix(folder) for path in await repo.tree(sha, folder)]
    return TreeOut(ref=ref, commit_sha=sha, files=files)


@router.get("/file")
async def get_file(
    product_id: UUID, path: str, request: Request, user: CurrentUser, db: Db, ref: Ref = None
) -> FileOut:
    folder = f"products/{(await find(db, Product, product_id, 'Product')).slug}/"
    repo = await request.app.state.repo.newest()
    sha = await repo.resolve(ref or request.app.state.settings.gitlab_default_branch)
    if folder + path not in await repo.tree(sha, folder):
        raise AppError(404, "not_found", f"There is no file {path[:200]!r} in this version")
    content = await repo.read(sha, folder + path)
    try:
        text = content.decode("utf-8") if len(content) <= _MAX_SHOWN and b"\0" not in content else None
    except UnicodeDecodeError:
        text = None
    return FileOut(path=path, text=text, size=len(content))
