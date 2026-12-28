from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from . import full_reading as full
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem

router = APIRouter(prefix="/api/books/{book_id}/full-readings")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


def check_book(db, owner, book, plan):
    with db.connect() as conn:
        if full.plan_row(conn, owner, plan)["book_id"] != book:
            raise Problem("not_found")


@router.post("/preview")
def preview(book_id: UUID, fields: full.PlanRequest, owner: Owner, db: Db):
    return full.prepare(db, owner, book_id, fields)


@router.get("/chapters")
def chapters(book_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return full.chapters(conn, owner, book_id)


@router.get("")
def listing(book_id: UUID, owner: Owner, db: Db):
    from . import books
    with db.connect() as conn:
        books.book_row(conn, owner, book_id)
        return conn.execute("""SELECT id,digest,state,essay_id,created_at FROM full_reading_plans
            WHERE owner_id=%s AND book_id=%s AND
              (state<>'prepared' OR reuse_plan_id IS NOT NULL OR snapshot->>'chapter_range' IS NOT NULL)
            ORDER BY created_at DESC""",
            (owner, book_id)).fetchall()


@router.get("/{plan_id}")
def detail(book_id: UUID, plan_id: UUID, owner: Owner, db: Db):
    check_book(db, owner, book_id, plan_id)
    return full.detail(db, owner, plan_id)


@router.post("/{plan_id}/launch", status_code=202)
def launch(book_id: UUID, plan_id: UUID, fields: full.Launch, owner: Owner, db: Db):
    check_book(db, owner, book_id, plan_id)
    return full.launch(db, owner, plan_id, fields)


@router.post("/{plan_id}/prepare-final")
def prepare_final(book_id: UUID, plan_id: UUID, owner: Owner, db: Db, fields: full.FinalRequest | None = None):
    check_book(db, owner, book_id, plan_id)
    return full.prepare_final(db, owner, book_id, plan_id, fields.pages if fields else None)


@router.post("/{plan_id}/{action}")
def control(book_id: UUID, plan_id: UUID, action: Literal["pause", "resume", "revoke"], owner: Owner, db: Db):
    check_book(db, owner, book_id, plan_id)
    return full.control(db, owner, plan_id, action)
