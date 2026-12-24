from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import portrait
from .db import Database
from .dependencies import get_database, owner_id
from .portrait_contracts import (
    Actuality, Confirmation, CreatePortraitLink, EditPortrait, Kind, NewPortrait,
    PortraitChange, PortraitExport, PortraitItem, PortraitSummary, ReviewPortrait,
)

router = APIRouter(prefix="/api/portrait")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Version = Annotated[int, Query(ge=1, le=2_147_483_647)]


@router.get("", response_model=list[PortraitSummary])
def list_items(owner: Owner, db: Db, view: Literal["active", "all"] = "active", kind: Kind | None = None,
               actuality: Actuality | None = None, confirmation: Confirmation | None = None,
               q: Annotated[str | None, Query(max_length=120)] = None):
    with db.connect() as conn:
        return portrait.list_items(conn, owner, view=view, kind=kind, actuality=actuality, confirmation=confirmation, query=q)


@router.get("/export", response_model=PortraitExport)
def export(response: Response, owner: Owner, db: Db):
    response.headers["Content-Disposition"] = 'attachment; filename="portrait.json"'
    with db.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return portrait.export(conn, owner)


@router.post("", response_model=PortraitItem, status_code=201)
def create_item(fields: NewPortrait, owner: Owner, db: Db):
    return portrait.create(db, owner, fields)


@router.get("/{item_id}", response_model=PortraitItem)
def get_item(item_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return portrait.detail(conn, owner, item_id)


@router.patch("/{item_id}", response_model=PortraitItem)
def edit_item(item_id: UUID, fields: EditPortrait, owner: Owner, db: Db):
    return portrait.edit(db, owner, item_id, fields)


@router.delete("/{item_id}", status_code=204)
def delete_item(item_id: UUID, version: Version, owner: Owner, db: Db):
    portrait.delete(db, owner, item_id, version)
    return Response(status_code=204)


@router.get("/{item_id}/history", response_model=list[PortraitChange])
def get_history(item_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return portrait.history(conn, owner, item_id)


@router.post("/{item_id}/review", response_model=PortraitItem)
def review(item_id: UUID, fields: ReviewPortrait, owner: Owner, db: Db):
    return portrait.review(db, owner, item_id, fields)


@router.post("/{item_id}/links", response_model=PortraitItem)
def add_link(item_id: UUID, fields: CreatePortraitLink, owner: Owner, db: Db):
    return portrait.add_link(db, owner, item_id, fields)


@router.delete("/{item_id}/links/{link_id}", response_model=PortraitItem)
def remove_link(item_id: UUID, link_id: UUID, version: Version, owner: Owner, db: Db):
    return portrait.remove_link(db, owner, item_id, link_id, version)
