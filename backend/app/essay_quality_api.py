import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from fastapi.encoders import jsonable_encoder

from . import essay_quality as quality
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem

router = APIRouter(prefix="/api/essay-quality")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("")
def listing(owner: Owner, db: Db):
    with db.connect() as conn:
        return conn.execute("""SELECT id, manifest_sha256, version FROM essay_quality_reviews
            WHERE owner_id=%s AND deleted_at IS NULL ORDER BY created_at DESC""", (owner,)).fetchall()


@router.post("/import")
def import_local(fields: quality.ImportRequest, owner: Owner, db: Db):
    identity, created = quality.import_pair(db, owner, fields.source)
    return {"id": identity, "created": created}


@router.get("/{identity}")
def detail(identity: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return quality.public(quality.get_row(conn, owner, identity))


@router.put("/{identity}/evaluation")
def evaluate(identity: UUID, fields: quality.Evaluation, owner: Owner, db: Db):
    return quality.save(db, owner, identity, fields)


@router.get("/{identity}/export")
def export(identity: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        data = quality.public(quality.get_row(conn, owner, identity))
    return Response(json.dumps(jsonable_encoder(data), ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="essay-quality.json"',
                             "Cache-Control": "no-store"})


@router.delete("/{identity}", status_code=204)
def remove(identity: UUID, owner: Owner, db: Db, version: Annotated[int, Query(ge=1)], confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    quality.delete(db, owner, identity, version)
    return Response(status_code=204)
