import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from fastapi.encoders import jsonable_encoder

from . import quality_comparison as quality
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem

router = APIRouter(prefix="/api/quality-comparisons")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]


@router.get("")
def listing(owner: Owner, db: Db):
    with db.connect() as conn:
        return conn.execute("""SELECT id, manifest_sha256, version, created_at, updated_at
            FROM quality_comparisons WHERE owner_id=%s AND deleted_at IS NULL ORDER BY created_at DESC""",
            (owner,)).fetchall()


@router.get("/{identity}")
def detail(identity: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return quality.public(quality.get_row(conn, owner, identity))


@router.put("/{identity}/evaluation")
def evaluate(identity: UUID, fields: quality.Evaluation, owner: Owner, db: Db):
    return quality.save_evaluation(db, owner, identity, fields)


@router.get("/{identity}/export")
def export(identity: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        data = quality.public(quality.get_row(conn, owner, identity))
    return Response(json.dumps(jsonable_encoder(data), ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="quality-comparison.json"',
                             "Cache-Control": "no-store"})


@router.delete("/{identity}", status_code=204)
def remove(identity: UUID, owner: Owner, db: Db, version: Annotated[int, Query(ge=1)], confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    quality.delete(db, owner, identity, version)
    return Response(status_code=204)
