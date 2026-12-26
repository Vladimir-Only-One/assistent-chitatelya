from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import reading_privacy as privacy, consented_reading as consent
from .db import Database
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/reading-consent")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.post("/demo")
def demo(owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.demo(conn, owner)


@router.post("/sources/{source_id}/prepare-book")
def prepare_book(source_id: UUID, owner: Owner, db: Db):
    return consent.fixture_state(db, owner, source_id)


@router.post("/previews/{preview_id}/launch", status_code=202)
def launch(preview_id: UUID, fields: consent.Launch, owner: Owner, db: Db):
    return consent.launch(db, owner, preview_id, fields)


@router.get("/runs/{essay_id}")
def run(essay_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return consent.result(conn, owner, essay_id)


@router.post("/sources/{source_id}/revise")
def revise(source_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.change_source(conn, owner, source_id)


@router.delete("/sources/{source_id}")
def remove_source(source_id: UUID, owner: Owner, db: Db):
    return consent.remove_source(db, owner, source_id)


@router.post("/previews")
def prepare(fields: privacy.PreviewRequest, owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.prepare(conn, owner, fields)


@router.get("/previews")
def list_previews(owner: Owner, db: Db, offset: Annotated[int, Query(ge=0)] = 0):
    with db.connect() as conn:
        return conn.execute("""SELECT p.id,CASE WHEN p.expires_at <= now() AND p.state <> 'revoked'
            THEN 'expired' ELSE p.state END AS state,p.expires_at,p.created_at,r.essay_id
            FROM reading_privacy_previews p LEFT JOIN reading_consent_runs r
            ON (r.owner_id,r.preview_id)=(p.owner_id,p.id)
            WHERE p.owner_id=%s ORDER BY p.created_at DESC,p.id LIMIT 20 OFFSET %s""", (owner, offset)).fetchall()


@router.get("/previews/{preview_id}")
def get_preview(preview_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.get_preview(conn, owner, preview_id)


@router.post("/previews/{preview_id}/confirm")
def confirm(preview_id: UUID, fields: privacy.Confirmation, owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.confirm(conn, owner, preview_id, fields)


@router.post("/previews/{preview_id}/revoke", status_code=204)
def revoke(preview_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        privacy.revoke(conn, owner, preview_id)
    return Response(status_code=204)


@router.get("/previews/{preview_id}/metadata")
def metadata(preview_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return privacy.export_metadata(conn, owner, preview_id)


@router.delete("/previews/{preview_id}", status_code=204)
def remove_preview(preview_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        privacy.delete_preview(conn, owner, preview_id)
    return Response(status_code=204)
