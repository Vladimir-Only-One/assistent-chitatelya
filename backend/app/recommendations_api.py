from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field, StringConstraints

from . import recommendations as rec
from .contracts import RequestBody
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/recommendations")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Goal = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")]


class SettingsEdit(RequestBody):
    version: Annotated[int, Field(ge=0)]
    use_interests: bool
    use_portrait: bool
    interest_ids: Annotated[list[UUID], Field(max_length=100)] = []


class RunCreate(RequestBody):
    goal: Goal


class Decision(RequestBody):
    version: Annotated[int, Field(ge=0)]
    state: Literal["saved", "rejected", "none"]
    reason: Reason = ""


@router.get("/settings")
def settings(owner: Owner, db: Db):
    with db.connect() as conn:
        return rec.get_settings(conn, owner)


@router.put("/settings")
def update_settings(fields: SettingsEdit, owner: Owner, db: Db):
    return rec.save_settings(db, owner, fields)


@router.get("/latest")
def latest(owner: Owner, db: Db):
    return rec.latest(db, owner)


@router.post("/runs", status_code=201)
def create(fields: RunCreate, owner: Owner, db: Db):
    return rec.create_run(db, owner, fields.goal)


@router.get("/runs/{item}")
def run(item: UUID, owner: Owner, db: Db):
    return rec.get_run(db, owner, item)


@router.get("/decisions")
def decisions(owner: Owner, db: Db):
    return rec.decisions(db, owner)


@router.put("/entries/{item}/decision")
def decide(item: UUID, fields: Decision, owner: Owner, db: Db):
    return rec.decide(db, owner, item, fields)
