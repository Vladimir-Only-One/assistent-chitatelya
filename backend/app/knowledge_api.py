from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from . import knowledge
from .db import Database
from .dependencies import get_database, owner_id
from .errors import Problem
from .knowledge_contracts import (Confirm, Edge, EdgeEdit, EdgeKind, Node, NodeEdit, NodeKind, SourceAdd,
                                  SourceType, Status)

router = APIRouter(prefix="/api/knowledge")
Owner = Annotated[UUID, Depends(owner_id)]
Db = Annotated[Database, Depends(get_database)]
Group = Literal["nodes", "edges"]


@router.get("/sources")
def available(owner: Owner, db: Db, query: str = "", source_type: SourceType | None = None):
    return knowledge.available(db, owner, query[:200], source_type)


@router.get("/sources/{source_type}/{source_id}")
def source(source_type: SourceType, source_id: UUID, owner: Owner, db: Db):
    with db.connect() as conn:
        return knowledge.source_row(conn, owner, source_type, source_id)


@router.get("/nodes")
def nodes(owner: Owner, db: Db, query: str = "", kind: NodeKind | None = None,
          status: Status | None = None, source_type: SourceType | None = None):
    return knowledge.listing(db, owner, "nodes", query[:200], kind, status, source_type)


@router.get("/edges")
def edges(owner: Owner, db: Db, query: str = "", kind: EdgeKind | None = None,
          status: Status | None = None, source_type: SourceType | None = None):
    return knowledge.listing(db, owner, "edges", query[:200], kind, status, source_type)


@router.post("/nodes", status_code=201)
def create_node(fields: Node, owner: Owner, db: Db):
    return knowledge.create(db, owner, "nodes", fields)


@router.post("/edges", status_code=201)
def create_edge(fields: Edge, owner: Owner, db: Db):
    return knowledge.create(db, owner, "edges", fields)


@router.patch("/nodes/{item}")
def edit_node(item: UUID, fields: NodeEdit, owner: Owner, db: Db):
    return knowledge.edit(db, owner, "nodes", item, fields)


@router.patch("/edges/{item}")
def edit_edge(item: UUID, fields: EdgeEdit, owner: Owner, db: Db):
    return knowledge.edit(db, owner, "edges", item, fields)


@router.get("/{group}/{item}")
def detail(group: Group, item: UUID, owner: Owner, db: Db):
    return knowledge.get(db, owner, group, item)


@router.post("/{group}/{item}/confirm")
def confirm(group: Group, item: UUID, fields: Confirm, owner: Owner, db: Db):
    return knowledge.confirm(db, owner, group, item, fields.version)


@router.post("/{group}/{item}/sources", status_code=201)
def add_source(group: Group, item: UUID, fields: SourceAdd, owner: Owner, db: Db):
    return knowledge.add_source(db, owner, group, item, fields)


@router.delete("/{group}/{item}/sources/{source_id}")
def remove_source(group: Group, item: UUID, source_id: UUID, owner: Owner, db: Db,
                  version: Annotated[int, Query(ge=1)], confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    return knowledge.remove_source(db, owner, group, item, source_id, version)


@router.get("/{group}/{item}/deletion")
def deletion(group: Group, item: UUID, owner: Owner, db: Db):
    return knowledge.deletion_preview(db, owner, group, item)


@router.delete("/{group}/{item}", status_code=204)
def remove(group: Group, item: UUID, owner: Owner, db: Db, version: Annotated[int, Query(ge=1)],
           impact: str, confirmed: bool = False):
    if not confirmed:
        raise Problem("invalid_request")
    knowledge.remove(db, owner, group, item, version, impact)
    return Response(status_code=204)
