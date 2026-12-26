from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import book_connections as connections
from .book_connections_contracts import Confirm, Connection, ConnectionEdit
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem

router = APIRouter(prefix="/api/book-connections")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("/books")
def books(owner: Owner, db: Db):
    return connections.available_books(db, owner)


@router.get("/books/{book}/fragments")
def fragments(book: UUID, owner: Owner, db: Db, query: str = "", offset: Annotated[int, Query(ge=0)] = 0):
    return connections.fragments(db, owner, book, query, offset)


@router.get("/books/{book}/impact")
def impact(book: UUID, owner: Owner, db: Db):
    return connections.book_impact(db, owner, book)


@router.get("")
def listing(owner: Owner, db: Db, query: str = ""):
    return connections.listing(db, owner, query)


@router.post("", status_code=201)
def create(fields: Connection, owner: Owner, db: Db):
    return connections.save(db, owner, fields)


@router.get("/{item}")
def detail(item: UUID, owner: Owner, db: Db):
    return connections.get(db, owner, item)


@router.patch("/{item}")
def edit(item: UUID, fields: ConnectionEdit, owner: Owner, db: Db):
    return connections.save(db, owner, fields, item)


@router.post("/{item}/confirm")
def confirm(item: UUID, fields: Confirm, owner: Owner, db: Db):
    return connections.confirm(db, owner, item, fields)


@router.get("/{item}/deletion")
def deletion(item: UUID, owner: Owner, db: Db):
    return connections.deletion_preview(db, owner, item)


@router.delete("/{item}", status_code=204)
def remove(item: UUID, owner: Owner, db: Db, version: Annotated[int, Query(ge=1)], confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    connections.remove(db, owner, item, version)
    return Response(status_code=204)
