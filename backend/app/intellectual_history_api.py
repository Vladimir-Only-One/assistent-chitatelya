from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from . import intellectual_history as history
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix='/api')
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Kind = Literal['portrait', 'reading', 'question', 'reflection', 'conversation_question', 'conversation_reflection']


@router.get('/books/{book_id}/reading-comparison')
def compare(book_id: UUID, left: UUID, right: UUID, owner: Owner, db: Db):
    return history.comparison(db, owner, book_id, left, right)


@router.get('/intellectual-history')
def timeline(owner: Owner, db: Db, kind: Kind | None = None, start: AwareDatetime | None = None,
             end: AwareDatetime | None = None, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
             limit: Annotated[int, Query(ge=1, le=100)] = 30):
    return history.timeline(db, owner, kind, start, end, offset, limit)


@router.get('/intellectual-history/{kind}/{identity}')
def detail(kind: Kind, identity: UUID, owner: Owner, db: Db,
           version: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1):
    return history.event_detail(db, owner, kind, identity, version)
