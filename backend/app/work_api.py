from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from . import work_analysis as work
from .db import Database
from .dependencies import get_database, owner_id
from .work_contracts import SearchWork, StartWork

router = APIRouter(prefix="/api/books/{book_id}/work")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("")
def listing(book_id: UUID, owner: Owner, db: Db):
    return work.list_runs(db, owner, book_id)


@router.post("", status_code=202)
def start(book_id: UUID, fields: StartWork, owner: Owner, db: Db):
    return work.start(db, owner, book_id, fields)


@router.post("/{run_id}/search")
def search(book_id: UUID, run_id: UUID, fields: SearchWork, owner: Owner, db: Db):
    return work.search(db, owner, book_id, run_id, fields)


@router.get("/{run_id}/chunks/{chunk_id}")
def source(book_id: UUID, run_id: UUID, chunk_id: UUID, owner: Owner, db: Db):
    return work.source(db, owner, book_id, run_id, chunk_id)
