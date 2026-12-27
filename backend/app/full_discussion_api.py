from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from . import full_discussion as discussion
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/books/{book_id}/reading-discussions")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.post("/preview")
def preview(book_id: UUID, fields: discussion.Preview, owner: Owner, db: Db):
    return discussion.prepare(db, owner, book_id, fields)


@router.post("/{turn_id}/confirm")
def confirm(book_id: UUID, turn_id: UUID, fields: discussion.Confirm, owner: Owner, db: Db):
    return discussion.send(db, owner, book_id, turn_id, fields)


@router.get("/{turn_id}/availability")
def availability(book_id: UUID, turn_id: UUID, owner: Owner, db: Db):
    return discussion.availability(db, owner, book_id, turn_id)


@router.get("/essay/{essay_id}")
def listing(book_id: UUID, essay_id: UUID, owner: Owner, db: Db):
    return discussion.listing(db, owner, book_id, essay_id)


@router.delete("/threads/{thread_id}", status_code=204)
def remove_thread(book_id: UUID, thread_id: UUID, owner: Owner, db: Db):
    discussion.remove_thread(db, owner, book_id, thread_id)
    return Response(status_code=204)
