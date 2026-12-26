from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from . import external_sources as sources
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem
from .external_contracts import Consent, MaterialEdit, SearchPreview

router = APIRouter(prefix="/api/external")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("/settings")
def settings(request: Request, owner: Owner, db: Db):
    return sources.settings(db, owner, request.app.state.external_search_provider)


@router.post("/searches/preview", status_code=201)
def preview(fields: SearchPreview, request: Request, owner: Owner, db: Db):
    return sources.preview(db, owner, fields, request.app.state.external_search_provider)


@router.get("/searches")
def searches(owner: Owner, db: Db):
    return sources.searches(db, owner)


@router.get("/searches/{item}")
def search(item: UUID, owner: Owner, db: Db):
    return sources.search_detail(db, owner, item)


@router.post("/searches/{item}/execute")
def execute(item: UUID, fields: Consent, request: Request, owner: Owner, db: Db):
    return sources.execute(db, owner, item, fields.consent, request.app.state.external_search_provider)


@router.post("/searches/{item}/cancel")
def cancel(item: UUID, owner: Owner, db: Db):
    return sources.cancel(db, owner, item)


@router.get("/materials")
def materials(owner: Owner, db: Db, query: Annotated[str, Query(max_length=200)] = ""):
    return sources.materials(db, owner, query)


@router.get("/materials/{item}")
def material(item: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return sources.material_row(conn, owner, item)


@router.patch("/materials/{item}")
def edit(item: UUID, fields: MaterialEdit, owner: Owner, db: Db):
    return sources.edit_material(db, owner, item, fields)


@router.delete("/materials/{item}", status_code=204)
def remove(item: UUID, owner: Owner, db: Db, version: Annotated[int, Query(ge=1)], confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    sources.remove_material(db, owner, item, version)
    return Response(status_code=204)
