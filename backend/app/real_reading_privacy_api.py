from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import real_reading_privacy as preview
from .db import Database, lock_owner
from .dependencies import get_database, owner_id

router = APIRouter(prefix="/api/real-reading-privacy")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("/candidates")
def candidates(owner: Owner, db: Db):
    with db.connect() as conn:
        return preview.candidates(conn, owner)


@router.post("/previews", status_code=201)
def prepare(fields: preview.Selection, owner: Owner, db: Db):
    with db.connect() as conn:
        return preview.prepare(conn, owner, fields)


@router.get("/previews")
def listing(owner: Owner, db: Db, offset: Annotated[int, Query(ge=0)] = 0):
    with db.connect() as conn:
        return conn.execute("""SELECT id,CASE WHEN expires_at<=now() AND state<>'revoked'
            THEN 'expired' ELSE state END AS state,expires_at,created_at FROM real_reading_previews
            WHERE owner_id=%s ORDER BY created_at DESC,id LIMIT 30 OFFSET %s""", (owner, offset)).fetchall()


@router.get("/previews/{id}")
def get(id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = preview.get_row(conn, owner, id)
        return preview.current(conn, owner, row) | {"id": id, "state": row["state"]}


@router.post("/previews/{id}/confirm")
def confirm(id: UUID, fields: preview.Confirm, owner: Owner, db: Db):
    with db.connect() as conn:
        return preview.confirm(conn, owner, id, fields)


@router.post("/previews/{id}/revoke", status_code=204)
def revoke(id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        preview.redact(conn, owner, id)
    return Response(status_code=204)


@router.delete("/previews/{id}", status_code=204)
def delete(id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        lock_owner(conn, owner)
        preview.get_row(conn, owner, id)
        conn.execute("DELETE FROM real_reading_previews WHERE owner_id=%s AND id=%s", (owner, id))
    return Response(status_code=204)


@router.get("/previews/{id}/metadata")
def metadata(id: UUID, owner: Owner, db: Db, response: Response):
    response.headers["Content-Disposition"] = 'attachment; filename="reading-preview-metadata.json"'
    with db.connect() as conn:
        return preview.metadata(conn, owner, id)
