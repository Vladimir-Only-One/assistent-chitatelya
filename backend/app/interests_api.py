from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import interests
from .db import Database
from .dependencies import get_database, owner_id
from .interests_contracts import EditInterestTopic, InterestChange, InterestTopic, NewInterestTopic, SaveInterestPreference

router = APIRouter(prefix="/api/interests")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Version = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("", response_model=list[InterestTopic])
def list_topics(owner: Owner, db: Db):
    return interests.list_topics(db, owner)


@router.post("/topics", response_model=InterestTopic, status_code=201)
def create_topic(fields: NewInterestTopic, owner: Owner, db: Db):
    return interests.create_topic(db, owner, fields)


@router.patch("/topics/{topic_id}", response_model=InterestTopic)
def edit_topic(topic_id: UUID, fields: EditInterestTopic, owner: Owner, db: Db):
    return interests.edit_topic(db, owner, topic_id, fields)


@router.delete("/topics/{topic_id}", status_code=204)
def delete_topic(topic_id: UUID, version: Version, owner: Owner, db: Db):
    interests.delete_topic(db, owner, topic_id, version)
    return Response(status_code=204)


@router.put("/{topic_id}/preference", response_model=InterestTopic)
def save_preference(topic_id: UUID, fields: SaveInterestPreference, owner: Owner, db: Db):
    return interests.save_preference(db, owner, topic_id, fields)


@router.delete("/{topic_id}/preference", response_model=InterestTopic)
def reset_preference(topic_id: UUID, version: Version, owner: Owner, db: Db):
    return interests.write_preference(db, owner, topic_id, version, None)


@router.get("/{topic_id}/history", response_model=list[InterestChange])
def history(topic_id: UUID, owner: Owner, db: Db):
    return interests.history(db, owner, topic_id)
