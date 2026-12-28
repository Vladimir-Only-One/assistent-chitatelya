from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import ValidationError

from . import books, book_usage
from .book_contracts import BookEdit, BookMetadata
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem

router = APIRouter(prefix="/api/books")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Format = Literal["txt", "epub", "pdf"]


@router.get("/settings")
def settings(db: Db):
    return {"max_bytes": db.settings.book_max_bytes}


@router.get("/unlinked-usage")
def unlinked_usage(owner: Owner, db: Db, page: int = Query(0, ge=0, le=100000)):
    return book_usage.report(db, owner, page=page)


@router.get("/{book_id}/usage")
def book_usage_report(book_id: UUID, owner: Owner, db: Db, page: int = Query(0, ge=0, le=100000)):
    return book_usage.report(db, owner, book_id, page)


@router.get("")
def listing(owner: Owner, db: Db, query: str = Query("", max_length=300), format: Format | None = None):
    return books.listing(db, owner, query, format)


@router.post("")
def upload(owner: Owner, db: Db, file: Annotated[UploadFile, File()],
           title: Annotated[str, Form()], author: Annotated[str, Form()],
           edition: Annotated[str | None, Form()] = None, language: Annotated[str | None, Form()] = None):
    try:
        fields = BookMetadata(title=title, author=author, edition=edition or None, language=language or None)
    except ValidationError:
        raise Problem("invalid_request") from None
    content = file.file.read(db.settings.book_max_bytes + 1)
    return books.upload(db, owner, file.filename, content, fields)


@router.get("/{book_id}")
def detail(book_id: UUID, owner: Owner, db: Db):
    return books.detail(db, owner, book_id)


@router.patch("/{book_id}")
def edit(book_id: UUID, fields: BookEdit, owner: Owner, db: Db):
    return books.edit(db, owner, book_id, fields)


@router.get("/{book_id}/sections/{section_id}")
def section(book_id: UUID, section_id: UUID, owner: Owner, db: Db,
            offset: int = Query(0, ge=0), limit: int = Query(12000, ge=1, le=30000), page: bool = False):
    reader = books.section_page if page else books.section_text
    return reader(db, owner, book_id, section_id, offset, limit)


@router.post("/{book_id}/reprocess")
def reprocess(book_id: UUID, owner: Owner, db: Db):
    return books.reprocess(db, owner, book_id)


@router.delete("/{book_id}", status_code=204)
def remove(book_id: UUID, owner: Owner, db: Db):
    books.remove(db, owner, book_id)
