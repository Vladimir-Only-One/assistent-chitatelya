from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from . import interviews
from .contracts import SendMessage
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem
from .interview_contracts import CandidateReview, ConversationReflection, NewSession, ScenarioChange, TopicDecision
from .interview_erase import delete_session

router = APIRouter(prefix="/api/interviews")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("/settings")
def settings(db: Db):
    return {"provider": db.settings.interview_provider, "max_chars": db.settings.chat_max_chars,
            "max_attempts": db.settings.chat_max_attempts}


@router.get("")
def list_interviews(owner: Owner, db: Db):
    return interviews.list_sessions(db, owner)


@router.post("", status_code=201)
def create_session(fields: NewSession, request: Request, owner: Owner, db: Db):
    if not fields.acknowledged:
        raise Problem("interview_ack_required")
    if fields.mode == "private":
        return request.app.state.private_interviews.create(owner, fields)
    return interviews.create(db, owner, fields)


@router.get("/{session_id}")
def get_interview(session_id: UUID, request: Request, owner: Owner, db: Db, private_session: bool = False):
    if private_session:
        return request.app.state.private_interviews.read(owner, session_id)
    return interviews.read(db, owner, session_id)


@router.post("/{session_id}/messages")
def send_message(session_id: UUID, fields: SendMessage, request: Request, response: Response, owner: Owner, db: Db,
                 private_session: bool = False):
    provider = request.app.state.interview_model
    correlation = request.state.correlation_id
    if private_session:
        result, status = request.app.state.private_interviews.send(db.settings, provider, owner, session_id, fields, correlation)
    else:
        result, status = interviews.send(db, provider, owner, session_id, fields, correlation)
    if status == "pending":
        response.status_code = 202
    return result


@router.post("/{session_id}/pause")
def pause(session_id: UUID, owner: Owner, db: Db):
    return interviews.change_status(db, owner, session_id, "paused")


@router.post("/{session_id}/resume")
def resume(session_id: UUID, owner: Owner, db: Db):
    return interviews.change_status(db, owner, session_id, "active")


@router.post("/{session_id}/complete")
def complete(session_id: UUID, owner: Owner, db: Db):
    return interviews.free_status(db, owner, session_id, "completed")


@router.post("/{session_id}/reopen")
def reopen(session_id: UUID, owner: Owner, db: Db):
    return interviews.free_status(db, owner, session_id, "active")


@router.post("/{session_id}/scenario")
def change_scenario(session_id: UUID, fields: ScenarioChange, request: Request, owner: Owner, db: Db,
                    private_session: bool = False):
    if private_session:
        return request.app.state.private_interviews.change_scenario(owner, session_id, fields)
    return interviews.change_scenario(db, owner, session_id, fields)


@router.post("/{session_id}/reflections")
def save_reflection(session_id: UUID, fields: ConversationReflection, owner: Owner, db: Db):
    return interviews.save_reflection(db, owner, session_id, fields)


@router.delete("/{session_id}/reflections/{reflection_id}")
def remove_reflection(session_id: UUID, reflection_id: UUID, owner: Owner, db: Db):
    return interviews.remove_reflection(db, owner, session_id, reflection_id)


@router.post("/{session_id}/topic")
def topic_decision(session_id: UUID, fields: TopicDecision, owner: Owner, db: Db):
    return interviews.topic_decision(db, owner, session_id, fields)


@router.delete("/{session_id}", status_code=204)
def remove(session_id: UUID, request: Request, owner: Owner, db: Db, private_session: bool = False):
    if private_session:
        request.app.state.private_interviews.delete(owner, session_id)
    else:
        delete_session(db, owner, session_id)
    return Response(status_code=204)


@router.get("/{session_id}/candidates")
def list_candidates(session_id: UUID, owner: Owner, db: Db):
    return interviews.candidates(db, owner, session_id)


@router.post("/{session_id}/candidates/{candidate_id}/review")
def review_candidate(session_id: UUID, candidate_id: UUID, fields: CandidateReview, owner: Owner, db: Db):
    return interviews.review_candidate(db, owner, session_id, candidate_id, fields)
