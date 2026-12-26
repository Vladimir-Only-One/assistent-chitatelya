import hashlib
import json

from .db import lock_owner
from .errors import Problem

TABLES = {"nodes": "knowledge_nodes", "edges": "knowledge_edges"}
SOURCE_COLUMNS = {"book_fragment": "book_section_id", "reading_reflection": "reading_id",
                  "conversation_reflection": "reflection_id"}


def row_for(conn, owner, group, item):
    row = conn.execute(f"SELECT * FROM {TABLES[group]} WHERE owner_id=%s AND id=%s", (owner, item)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def check_version(row, version):
    if row["version"] != version:
        raise Problem("knowledge_version", current_version=row["version"])


def source_row(conn, owner, source_type, source_id):
    row = conn.execute("""SELECT * FROM knowledge_available_sources
                          WHERE owner_id=%s AND source_type=%s AND source_id=%s""",
                       (owner, source_type, source_id)).fetchone()
    if not row:
        raise Problem("not_found")
    return {k: v for k, v in row.items() if k != "owner_id"}


def sources(conn, owner, group, item):
    column = "node_id" if group == "nodes" else "edge_id"
    return conn.execute(f"""SELECT s.id,s.source_type,s.source_id,a.title,left(a.text,6000) AS text,
        a.book_id,a.section_id,a.offset_char,a.essay_id,a.session_id,a.record_id
        FROM knowledge_sources s JOIN knowledge_available_sources a
        ON (a.owner_id,a.source_type,a.source_id)=(s.owner_id,s.source_type,s.source_id)
        WHERE s.owner_id=%s AND s.{column}=%s ORDER BY s.id""", (owner, item)).fetchall()


def detail(conn, owner, group, item):
    row = row_for(conn, owner, group, item)
    row.pop("owner_id")
    row["sources"] = sources(conn, owner, group, item)
    if group == "nodes":
        row["edges"] = conn.execute("""SELECT e.id,e.from_id,e.to_id,e.kind,e.explanation,e.status,e.version,
            a.name AS from_name,b.name AS to_name FROM knowledge_edges e
            JOIN knowledge_nodes a ON (a.owner_id,a.id)=(e.owner_id,e.from_id)
            JOIN knowledge_nodes b ON (b.owner_id,b.id)=(e.owner_id,e.to_id)
            WHERE e.owner_id=%s AND (e.from_id=%s OR e.to_id=%s) ORDER BY e.created_at,e.id""",
            (owner, item, item)).fetchall()
    else:
        row["from_name"] = row_for(conn, owner, "nodes", row["from_id"])["name"]
        row["to_name"] = row_for(conn, owner, "nodes", row["to_id"])["name"]
    return row


def get(db, owner, group, item):
    with db.connect() as conn:
        return detail(conn, owner, group, item)


def listing(db, owner, group, query="", kind=None, status=None, source_type=None):
    column = "node_id" if group == "nodes" else "edge_id"
    search = "n.name || ' ' || n.description" if group == "nodes" else "n.explanation"
    extra = ", a.name AS from_name, b.name AS to_name" if group == "edges" else ""
    joins = """JOIN knowledge_nodes a ON (a.owner_id,a.id)=(n.owner_id,n.from_id)
               JOIN knowledge_nodes b ON (b.owner_id,b.id)=(n.owner_id,n.to_id)""" if group == "edges" else ""
    with db.connect() as conn:
        rows = conn.execute(f"""SELECT n.* {extra} FROM {TABLES[group]} n {joins} WHERE n.owner_id=%s
            AND (%s::text IS NULL OR n.kind=%s) AND (%s::text IS NULL OR n.status=%s)
            AND strpos(knowledge_fold({search}),knowledge_fold(%s))>0
            AND (%s::text IS NULL OR EXISTS (SELECT 1 FROM knowledge_sources s
                WHERE s.owner_id=n.owner_id AND s.{column}=n.id AND s.source_type=%s))
            ORDER BY n.updated_at DESC,n.id""",
            (owner, kind, kind, status, status, query, source_type, source_type)).fetchall()
        return [{k: v for k, v in row.items() if k != "owner_id"} for row in rows]


def available(db, owner, query="", source_type=None):
    with db.connect() as conn:
        return conn.execute("""SELECT source_type,source_id,title,left(text,400) AS text,book_id,section_id,
            offset_char,essay_id,session_id,record_id FROM knowledge_available_sources
            WHERE owner_id=%s AND (%s::text IS NULL OR source_type=%s)
            AND strpos(knowledge_fold(title || ' ' || text),knowledge_fold(%s))>0
            ORDER BY title,source_type,offset_char NULLS LAST,source_id LIMIT 100""", (owner, source_type, source_type, query)).fetchall()


def validate_node(conn, owner, fields, item=None):
    duplicate = conn.execute("""SELECT 1 FROM knowledge_nodes WHERE owner_id=%s AND kind=%s
        AND knowledge_fold(btrim(name))=knowledge_fold(btrim(%s)) AND (%s::uuid IS NULL OR id<>%s)""",
        (owner, fields.kind, fields.name, item, item)).fetchone()
    if duplicate:
        raise Problem("knowledge_duplicate")


def validate_edge(conn, owner, fields, item=None):
    if fields.from_id == fields.to_id:
        raise Problem("knowledge_self_link")
    row_for(conn, owner, "nodes", fields.from_id)
    row_for(conn, owner, "nodes", fields.to_id)
    duplicate = conn.execute("""SELECT 1 FROM knowledge_edges WHERE owner_id=%s
        AND ((from_id=%s AND to_id=%s) OR (kind IN ('relates','contradicts') AND from_id=%s AND to_id=%s))
        AND kind=%s AND (%s::uuid IS NULL OR id<>%s)""",
        (owner, fields.from_id, fields.to_id, fields.to_id, fields.from_id, fields.kind, item, item)).fetchone()
    if duplicate:
        raise Problem("knowledge_duplicate")


def create(db, owner, group, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        if group == "nodes":
            validate_node(conn, owner, fields)
            row = conn.execute("INSERT INTO knowledge_nodes(owner_id,kind,name,description) VALUES (%s,%s,%s,%s) RETURNING id",
                               (owner, fields.kind, fields.name, fields.description)).fetchone()
        else:
            validate_edge(conn, owner, fields)
            row = conn.execute("""INSERT INTO knowledge_edges(owner_id,from_id,to_id,kind,explanation)
                VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                (owner, fields.from_id, fields.to_id, fields.kind, fields.explanation)).fetchone()
        return detail(conn, owner, group, row["id"])


def edit(db, owner, group, item, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        check_version(row_for(conn, owner, group, item), fields.version)
        if group == "nodes":
            validate_node(conn, owner, fields, item)
            conn.execute("""UPDATE knowledge_nodes SET kind=%s,name=%s,description=%s,status='draft',
                version=version+1,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                (fields.kind, fields.name, fields.description, owner, item))
        else:
            validate_edge(conn, owner, fields, item)
            conn.execute("""UPDATE knowledge_edges SET from_id=%s,to_id=%s,kind=%s,explanation=%s,status='draft',
                version=version+1,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                (fields.from_id, fields.to_id, fields.kind, fields.explanation, owner, item))
        return detail(conn, owner, group, item)


def confirm(db, owner, group, item, version):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = row_for(conn, owner, group, item)
        check_version(row, version)
        if not sources(conn, owner, group, item):
            raise Problem("knowledge_source_required")
        if group == "edges" and any(row_for(conn, owner, "nodes", row[key])["status"] != "confirmed"
                                    for key in ("from_id", "to_id")):
            raise Problem("knowledge_nodes_required")
        if row["status"] != "confirmed":
            conn.execute(f"""UPDATE {TABLES[group]} SET status='confirmed',version=version+1,
                             updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, item))
        return detail(conn, owner, group, item)


def touch(conn, owner, group, item):
    conn.execute(f"""UPDATE {TABLES[group]} SET status='draft',version=version+1,
                     updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, item))


def add_source(db, owner, group, item, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        check_version(row_for(conn, owner, group, item), fields.version)
        src = source_row(conn, owner, fields.source_type, fields.source_id)
        column = "node_id" if group == "nodes" else "edge_id"
        if conn.execute(f"""SELECT 1 FROM knowledge_sources WHERE owner_id=%s AND {column}=%s
            AND source_type=%s AND source_id=%s""", (owner, item, fields.source_type, fields.source_id)).fetchone():
            raise Problem("knowledge_duplicate")
        source_column = SOURCE_COLUMNS[fields.source_type]
        target = src["section_id"] if fields.source_type == "book_fragment" else fields.source_id
        offset = src["offset_char"] if fields.source_type == "book_fragment" else None
        conn.execute(f"""INSERT INTO knowledge_sources(owner_id,{column},source_type,source_id,{source_column},book_offset)
                         VALUES (%s,%s,%s,%s,%s,%s)""", (owner, item, fields.source_type, fields.source_id, target, offset))
        touch(conn, owner, group, item)
        return detail(conn, owner, group, item)


def remove_source(db, owner, group, item, source_id, version):
    with db.connect() as conn:
        lock_owner(conn, owner)
        check_version(row_for(conn, owner, group, item), version)
        column = "node_id" if group == "nodes" else "edge_id"
        result = conn.execute(f"DELETE FROM knowledge_sources WHERE owner_id=%s AND {column}=%s AND id=%s",
                              (owner, item, source_id))
        if not result.rowcount:
            raise Problem("not_found")
        touch(conn, owner, group, item)
        return detail(conn, owner, group, item)


def impact(conn, owner, group, item):
    row = detail(conn, owner, group, item)
    edges = row.get("edges", [])
    payload = [row["version"], [(str(e["id"]), e["version"]) for e in edges],
               [str(s["id"]) for s in row["sources"]]]
    token = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return {"version": row["version"], "impact": token, "edges": edges, "source_count": len(row["sources"])}


def deletion_preview(db, owner, group, item):
    with db.connect() as conn:
        return impact(conn, owner, group, item)


def remove(db, owner, group, item, version, token):
    with db.connect() as conn:
        lock_owner(conn, owner)
        current = impact(conn, owner, group, item)
        if current["version"] != version or current["impact"] != token:
            raise Problem("knowledge_version", current_version=current["version"])
        conn.execute(f"DELETE FROM {TABLES[group]} WHERE owner_id=%s AND id=%s", (owner, item))
