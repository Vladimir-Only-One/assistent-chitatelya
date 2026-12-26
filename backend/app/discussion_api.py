from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import Field, StringConstraints

from . import discussion
from .contracts import RequestBody
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/discussion")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Index = Annotated[int, Field(ge=0, le=10000)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200, pattern=r"^[^\x00]*$")]


class Selection(RequestBody):
    essay_id: UUID
    paragraph: Index
    note_index: Index | None = None
    request_key: UUID


class Start(Selection):
    use_portrait: bool = False


class Save(Selection):
    kind: Literal["question", "reflection"]
    content: Text
    session_id: UUID | None = None


class Update(RequestBody):
    version: Annotated[int, Field(ge=1)]
    content: Text
    status: Literal["open", "closed"]


class Reopen(RequestBody):
    request_key: UUID
    use_portrait: bool = False


@router.post("/sessions", status_code=201)
def start(fields: Start, owner: Owner, db: Db):
    return discussion.start(db, owner, fields)


@router.post("/sessions/{session_id}/complete")
def complete(session_id: UUID, owner: Owner, db: Db):
    return discussion.change_status(db, owner, session_id, "completed")


@router.post("/sessions/{session_id}/reopen")
def reopen_session(session_id: UUID, owner: Owner, db: Db):
    return discussion.change_status(db, owner, session_id, "active")


@router.get("/reflections")
def listing(owner: Owner, db: Db, query: str = "", status: Literal["open", "closed"] | None = None):
    return discussion.listing(db, owner, query, status)


@router.post("/reflections", status_code=201)
def save(fields: Save, owner: Owner, db: Db):
    return discussion.save(db, owner, fields)


@router.patch("/reflections/{reflection_id}")
def update(reflection_id: UUID, fields: Update, owner: Owner, db: Db):
    return discussion.update(db, owner, reflection_id, fields)


@router.post("/reflections/{reflection_id}/discussion")
def reopen(reflection_id: UUID, fields: Reopen, owner: Owner, db: Db):
    return discussion.reopen(db, owner, reflection_id, fields.request_key, fields.use_portrait)


@router.delete("/reflections/{reflection_id}", status_code=204)
def remove(reflection_id: UUID, owner: Owner, db: Db):
    discussion.remove(db, owner, reflection_id)
    return Response(status_code=204)
