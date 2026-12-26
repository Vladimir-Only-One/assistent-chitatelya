from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from . import voice
from .contracts import RequestBody
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/voice")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


class VoiceSettings(RequestBody):
    version: Annotated[int, Field(ge=0)]
    enabled: bool


class Speech(RequestBody):
    session_id: UUID
    message_id: UUID | None = None
    private_session: bool = False
    consent: bool


@router.get("/settings")
def settings(request: Request, owner: Owner, db: Db):
    with db.connect() as conn:
        return voice.settings(conn, owner, db.settings, request.app.state.voice_provider)


@router.put("/settings")
def update(fields: VoiceSettings, request: Request, owner: Owner, db: Db):
    voice.update_settings(db, owner, fields)
    return settings(request, owner, db)


@router.post("/transcribe")
async def transcribe(request: Request, owner: Owner, db: Db, session_id: UUID, consent: bool = False,
                     private_session: bool = False, retention_consent: bool = False,
                     retain_days: Annotated[int | None, Query(ge=1, le=7)] = None):
    from starlette.concurrency import run_in_threadpool
    data = await request.body()
    return await run_in_threadpool(voice.transcribe, db, request.app.state.voice_provider,
        request.app.state.private_interviews, owner, session_id, private_session, data, consent, retention_consent, retain_days)


@router.post("/speech")
def speech(fields: Speech, request: Request, owner: Owner, db: Db):
    return voice.speech(db, request.app.state.voice_provider, request.app.state.private_interviews, owner, fields)


@router.get("/clips")
def clips(owner: Owner, db: Db):
    return voice.clips(db, owner)


@router.post("/clips", status_code=201)
async def retain(request: Request, owner: Owner, db: Db, session_id: UUID, consent: bool = False,
                 private_session: bool = False, days: Annotated[int, Query(ge=1, le=7)] = 1):
    from starlette.concurrency import run_in_threadpool
    data = await request.body()
    return await run_in_threadpool(voice.retain, db, request.app.state.private_interviews,
                                   owner, session_id, private_session, data, consent, days)


@router.get("/clips/{item}/audio")
def audio(item: UUID, owner: Owner, db: Db):
    return Response(voice.clip_audio(db, owner, item), media_type="audio/wav")


@router.delete("/clips/{item}", status_code=204)
def remove(item: UUID, owner: Owner, db: Db, confirmed: bool = False):
    from .errors import Problem
    if not confirmed:
        raise Problem("voice_consent")
    voice.delete_clip(db, owner, item)
    return Response(status_code=204)
