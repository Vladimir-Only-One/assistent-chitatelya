from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from fastapi.responses import PlainTextResponse

from . import reading
from .db import Database
from .dependencies import get_database, owner_id
from .reading_contracts import NewReading, ReadingPreview

router = APIRouter(prefix="/api/books/{book_id}/readings")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.post("/preview")
def preview(book_id: UUID, fields: ReadingPreview, owner: Owner, db: Db):
    return reading.preview(db, owner, book_id, fields.run_id, fields.goal, fields.context_mode, fields.history_at)


@router.get("")
def listing(book_id: UUID, owner: Owner, db: Db):
    return reading.listing(db, owner, book_id)


@router.post("", status_code=202)
def create(book_id: UUID, fields: NewReading, owner: Owner, db: Db):
    return reading.create(db, owner, book_id, fields)


@router.get("/{essay_id}")
def detail(book_id: UUID, essay_id: UUID, owner: Owner, db: Db):
    return reading.detail(db, owner, book_id, essay_id)


@router.post("/{essay_id}/retry", status_code=202)
def retry(book_id: UUID, essay_id: UUID, owner: Owner, db: Db):
    return reading.retry(db, owner, book_id, essay_id)


@router.get("/{essay_id}/markdown", response_class=PlainTextResponse)
def markdown(book_id: UUID, essay_id: UUID, owner: Owner, db: Db):
    return PlainTextResponse(reading.export_markdown(db, owner, book_id, essay_id),
                             media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="reading.md"'})


@router.delete("/{essay_id}", status_code=204)
def remove(book_id: UUID, essay_id: UUID, owner: Owner, db: Db):
    reading.remove(db, owner, book_id, essay_id)
    return Response(status_code=204)
