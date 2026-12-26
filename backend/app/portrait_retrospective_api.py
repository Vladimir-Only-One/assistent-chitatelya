from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel

from . import portrait_retrospective as retrospective
from .db import Database
from .dependencies import get_database, owner_id
from .portrait_contracts import PortraitChange, PortraitSnapshot

router = APIRouter(prefix='/api/portrait/retrospective')
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Action = Literal['created', 'edited', 'reviewed', 'link_added', 'link_removed', 'related_deleted', 'interview_source_removed']


class EventItem(BaseModel):
    id: UUID
    version: int


class Event(BaseModel):
    at: AwareDatetime
    action: Action
    items: list[EventItem]


class Events(BaseModel):
    events: list[Event]
    total: int
    complete: bool


class HistoricalItem(EventItem):
    changed_at: AwareDatetime
    value: PortraitSnapshot


class State(BaseModel):
    at: AwareDatetime
    items: list[HistoricalItem]
    complete: bool


@router.get('/events', response_model=Events)
def events(owner: Owner, db: Db, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
           limit: Annotated[int, Query(ge=1, le=100)] = 50, action: Action | None = None):
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        return retrospective.events(conn, owner, offset, limit, action)


@router.get('/state', response_model=State)
def state(at: AwareDatetime, owner: Owner, db: Db):
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        return retrospective.state(conn, owner, at.astimezone(timezone.utc))


@router.get('/items/{item_id}', response_model=list[PortraitChange])
def item_history(item_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        return retrospective.item_history(conn, owner, item_id)
