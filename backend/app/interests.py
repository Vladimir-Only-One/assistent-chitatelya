from unicodedata import normalize
from uuid import UUID

from psycopg.types.json import Jsonb

from .db import Database, lock_owner
from .errors import Problem
from .interests_contracts import EditInterestTopic, NewInterestTopic, SaveInterestPreference


TOPIC_QUERY = """
    SELECT t.id, t.name, t.parent_id, t.owner_id,
           CASE WHEN t.owner_id IS NULL THEN 'catalog' ELSE 'personal' END AS source,
           t.created_at, t.updated_at, COALESCE(h.version, 0) AS version,
           CASE WHEN p.owner_id IS NOT NULL THEN jsonb_build_object(
               'status', p.status, 'motives', p.motives, 'note', p.note,
               'created_at', p.created_at, 'updated_at', p.updated_at
           ) END AS preference
    FROM interest_topics t
    LEFT JOIN interest_preferences p ON p.topic_id = t.id AND p.owner_id = %s
    LEFT JOIN LATERAL (
        SELECT version FROM interest_history
        WHERE topic_id = t.id AND owner_id = %s ORDER BY version DESC LIMIT 1
    ) h ON true
    WHERE (t.owner_id IS NULL OR t.owner_id = %s)
"""


def get_topic(conn, owner: UUID, topic_id: UUID):
    row = conn.execute(f"{TOPIC_QUERY} AND t.id = %s", (owner, owner, owner, topic_id)).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def list_topics(db: Database, owner: UUID):
    with db.connect() as conn:
        return topics_for_owner(conn, owner)


def topics_for_owner(conn, owner: UUID):
    return conn.execute(f"{TOPIC_QUERY} ORDER BY t.name_key, t.id", (owner, owner, owner)).fetchall()


def history(db: Database, owner: UUID, topic_id: UUID):
    with db.connect() as conn:
        get_topic(conn, owner, topic_id)
        return conn.execute(
            """SELECT version, kind, previous, current, changed_at FROM interest_history
               WHERE owner_id = %s AND topic_id = %s ORDER BY version DESC""", (owner, topic_id),
        ).fetchall()


def name_key(name: str) -> str:
    return normalize("NFC", " ".join(name.split()).casefold())


def check_duplicate(conn, owner: UUID, key: str, parent_id: UUID | None, skip_id: UUID | None = None):
    duplicate = conn.execute(
        """SELECT id FROM interest_topics WHERE (owner_id IS NULL OR owner_id = %s)
           AND parent_id IS NOT DISTINCT FROM %s AND name_key = %s AND id IS DISTINCT FROM %s""",
        (owner, parent_id, key, skip_id),
    ).fetchone()
    if duplicate:
        raise Problem("interest_duplicate", topic_id=str(duplicate["id"]))


def get_parent(conn, owner: UUID, parent_id: UUID | None, editing: UUID | None = None):
    if parent_id is None:
        return None
    row = get_topic(conn, owner, parent_id)
    if editing is not None and conn.execute(
        """WITH RECURSIVE ancestors AS (
               SELECT id, parent_id FROM interest_topics WHERE id = %s
               UNION
               SELECT t.id, t.parent_id FROM interest_topics t JOIN ancestors a ON t.id = a.parent_id
           ) SELECT EXISTS (SELECT 1 FROM ancestors WHERE id = %s) AS cycle""", (parent_id, editing),
    ).fetchone()["cycle"]:
        raise Problem("interest_cycle")
    return row


def topic_snapshot(name: str, parent) -> dict:
    return {"name": name, "parent_id": str(parent["id"]) if parent else None,
            "parent_name": parent["name"] if parent else None}


def record_change(conn, owner: UUID, topic_id: UUID, version: int, kind: str, previous, current):
    conn.execute(
        """INSERT INTO interest_history (owner_id, topic_id, version, kind, previous, current)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (owner, topic_id, version, kind,
         None if previous is None else Jsonb(previous), None if current is None else Jsonb(current)),
    )


def check_version(row, expected: int) -> None:
    if row["version"] != expected:
        raise Problem("interest_version_conflict", current_version=row["version"])


def check_personal(row) -> None:
    if row["owner_id"] is None:
        raise Problem("interest_catalog_read_only")


def create_topic(db: Database, owner: UUID, fields: NewInterestTopic):
    with db.connect() as conn:
        lock_owner(conn, owner)
        parent = get_parent(conn, owner, fields.parent_id)
        key = name_key(fields.name)
        check_duplicate(conn, owner, key, fields.parent_id)
        saved = conn.execute(
            """INSERT INTO interest_topics (owner_id, parent_id, name, name_key)
               VALUES (%s, %s, %s, %s) RETURNING id""", (owner, fields.parent_id, fields.name, key),
        ).fetchone()
        topic_id = saved["id"]
        record_change(conn, owner, topic_id, 1, "topic_created", None, topic_snapshot(fields.name, parent))
        return get_topic(conn, owner, topic_id)


def edit_topic(db: Database, owner: UUID, topic_id: UUID, fields: EditInterestTopic):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = get_topic(conn, owner, topic_id)
        check_personal(row)
        check_version(row, fields.version)
        name = fields.name if fields.name is not None else row["name"]
        parent_id = fields.parent_id if "parent_id" in fields.model_fields_set else row["parent_id"]
        if (row["name"], row["parent_id"]) == (name, parent_id):
            return row
        parent = get_parent(conn, owner, parent_id, topic_id)
        key = name_key(name)
        check_duplicate(conn, owner, key, parent_id, topic_id)
        previous = topic_snapshot(row["name"], get_parent(conn, owner, row["parent_id"]))
        conn.execute(
            """UPDATE interest_topics SET name = %s, name_key = %s, parent_id = %s, updated_at = clock_timestamp()
               WHERE id = %s AND owner_id = %s""", (name, key, parent_id, topic_id, owner),
        )
        record_change(conn, owner, topic_id, fields.version + 1, "topic_updated", previous, topic_snapshot(name, parent))
        return get_topic(conn, owner, topic_id)


def delete_topic(db: Database, owner: UUID, topic_id: UUID, version: int) -> None:
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = get_topic(conn, owner, topic_id)
        check_personal(row)
        check_version(row, version)
        if conn.execute("SELECT 1 FROM interest_topics WHERE parent_id = %s LIMIT 1", (topic_id,)).fetchone():
            raise Problem("interest_has_children")
        # A moved topic's history can also contain the name of the deleted parent.
        conn.execute(
            """UPDATE interest_history
               SET previous = CASE WHEN previous->>'parent_id' = %(target)s
                                THEN (previous - 'parent_id' - 'parent_name') || '{"parent_removed":true}'::jsonb
                                ELSE previous END,
                   current = CASE WHEN current->>'parent_id' = %(target)s
                                THEN (current - 'parent_id' - 'parent_name') || '{"parent_removed":true}'::jsonb
                                ELSE current END
               WHERE owner_id = %(owner)s AND (previous->>'parent_id' = %(target)s OR current->>'parent_id' = %(target)s)""",
            {"target": str(topic_id), "owner": owner},
        )
        conn.execute("DELETE FROM interest_topics WHERE id = %s AND owner_id = %s", (topic_id, owner))


def write_preference(db: Database, owner: UUID, topic_id: UUID, version: int, current: dict | None):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = get_topic(conn, owner, topic_id)
        check_version(row, version)
        saved = row["preference"]
        previous = {field: saved[field] for field in ("status", "motives", "note")} if saved else None
        if current == previous:
            return row
        if current is None:
            conn.execute("DELETE FROM interest_preferences WHERE owner_id = %s AND topic_id = %s", (owner, topic_id))
            action = "preference_reset"
        else:
            conn.execute(
                """INSERT INTO interest_preferences (owner_id, topic_id, status, motives, note)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (owner_id, topic_id) DO UPDATE SET
                       status = EXCLUDED.status, motives = EXCLUDED.motives, note = EXCLUDED.note,
                       updated_at = clock_timestamp()""",
                (owner, topic_id, current["status"], current["motives"], current["note"]),
            )
            action = "preference_saved"
        record_change(conn, owner, topic_id, version + 1, action, previous, current)
        return get_topic(conn, owner, topic_id)


def save_preference(db: Database, owner: UUID, topic_id: UUID, fields: SaveInterestPreference):
    note = (fields.note or "").strip() or None
    values = {"status": fields.status, "motives": fields.motives, "note": note}
    if fields.status == "unexplored" and not fields.motives and note is None:
        return write_preference(db, owner, topic_id, fields.version, None)
    return write_preference(db, owner, topic_id, fields.version, values)
