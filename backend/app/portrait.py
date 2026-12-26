import json
from datetime import date, datetime, timezone
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import ValidationError

from . import interests
from .db import Database, lock_owner
from .errors import Problem
from .portrait_contracts import ExistingSource, ManualSource, PortraitFields


ITEM_FIELDS = tuple(PortraitFields.model_fields)
ITEM_QUERY = """
    SELECT p.id, p.kind, p.content, p.origin, p.actuality, p.confirmation, p.reviewed_at,
           p.arguments, p.conditions, p.valid_from, p.valid_until, p.topic_id,
           p.version, p.created_at, p.updated_at,
           (p.actuality = 'current' AND p.confirmation <> 'rejected'
               AND (p.valid_from IS NULL OR p.valid_from <= CURRENT_DATE)
               AND (p.valid_until IS NULL OR p.valid_until >= CURRENT_DATE)
               AND (p.origin = 'direct_statement' OR EXISTS (
                   SELECT 1 FROM portrait_item_sources s
                   JOIN portrait_sources b ON (b.owner_id, b.id) = (s.owner_id, s.source_id)
                   WHERE s.owner_id = p.owner_id AND s.item_id = p.id AND (b.kind = 'manual' OR b.message_id IS NOT NULL)
               ))) AS active
    FROM portrait_items p WHERE p.owner_id = %s
"""


def get_item(conn, owner: UUID, item_id: UUID):
    row = conn.execute(f"{ITEM_QUERY} AND p.id = %s", (owner, item_id)).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def list_items(conn, owner: UUID, *, view="all", kind=None, actuality=None, confirmation=None, query=None):
    rows = conn.execute(f"{ITEM_QUERY} ORDER BY p.updated_at DESC, p.id", (owner,)).fetchall()
    term = query.strip().casefold() if query else ""
    return [row for row in rows if (
        (view == "all" or row["active"])
        and (kind is None or row["kind"] == kind)
        and (actuality is None or row["actuality"] == actuality)
        and (confirmation is None or row["confirmation"] == confirmation)
        and (not term or any(term in (row[field] or "").casefold() for field in ("content", "arguments", "conditions")))
    )]


def get_sources(conn, owner: UUID, item_id: UUID):
    return conn.execute(
        """SELECT b.id, b.kind, b.text, b.occurred_on, b.message_id, b.dialog_id, left(m.content, 400) AS excerpt
           FROM portrait_item_sources s
           JOIN portrait_sources b ON (b.owner_id, b.id) = (s.owner_id, s.source_id)
           LEFT JOIN messages m ON (m.owner_id, m.dialog_id, m.id) = (b.owner_id, b.dialog_id, b.message_id)
           WHERE s.owner_id = %s AND s.item_id = %s ORDER BY s.position""", (owner, item_id),
    ).fetchall()


def get_links(conn, owner: UUID, item_id: UUID):
    return conn.execute(
        """SELECT id, from_id, to_id, kind, created_at FROM portrait_links
           WHERE owner_id = %s AND (from_id = %s OR to_id = %s) ORDER BY created_at, id""",
        (owner, item_id, item_id),
    ).fetchall()


def detail(conn, owner: UUID, item_id: UUID):
    return {**get_item(conn, owner, item_id), "sources": get_sources(conn, owner, item_id),
            "links": get_links(conn, owner, item_id)}


def snapshot(item):
    fields = (*ITEM_FIELDS, "confirmation", "reviewed_at")
    sources = [{key: value for key, value in source.items() if key != "excerpt"} for source in item["sources"]]
    return {**{field: item[field] for field in fields}, "sources": sources, "links": item["links"]}


def json_value(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def record(conn, owner: UUID, current, action: str, previous=None, reason=None):
    def dump(value):
        return json.dumps(value, default=json_value, ensure_ascii=False)

    conn.execute(
        """INSERT INTO portrait_history (owner_id, item_id, version, actor_id, action, reason, previous, current)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (owner, current["id"], current["version"], owner, action, reason or None,
         Jsonb(previous, dumps=dump) if previous is not None else None, Jsonb(snapshot(current), dumps=dump)),
    )


def history(conn, owner: UUID, item_id: UUID):
    get_item(conn, owner, item_id)
    rows = conn.execute(
        """SELECT version, actor_id, action, reason, previous, current, changed_at FROM portrait_history
           WHERE owner_id = %s AND item_id = %s ORDER BY version DESC""", (owner, item_id),
    ).fetchall()
    snapshots = [value for row in rows for value in (row["previous"], row["current"]) if value is not None]
    message_ids = {source["message_id"] for value in snapshots for source in value["sources"] if source["message_id"]}
    if message_ids:
        accessible = {str(row["id"]) for row in conn.execute(
            "SELECT id FROM messages WHERE owner_id = %s AND id = ANY(%s::uuid[])", (owner, list(message_ids)),
        )}
        for value in snapshots:
            for source in value["sources"]:
                if source["message_id"] and source["message_id"] not in accessible:
                    source["message_id"] = source["dialog_id"] = None
    return rows


def check_version(item, version: int):
    if item["version"] != version:
        raise Problem("portrait_version_conflict", current_version=item["version"])


def source_signature(source):
    return tuple(source[key] for key in ("kind", "text", "occurred_on", "message_id"))


def resolve_source(conn, owner: UUID, entry, previous):
    if isinstance(entry, ExistingSource):
        source = conn.execute(
            """SELECT id, kind, text, occurred_on, message_id, dialog_id FROM portrait_sources
               WHERE owner_id = %s AND id = %s""", (owner, entry.source_id),
        ).fetchone()
        if source is None:
            raise Problem("not_found")
        return source

    if isinstance(entry, ManualSource):
        existing_date = next((base["occurred_on"] for base in previous if base["kind"] == "manual" and base["text"] == entry.text), None)
        source = dict(kind="manual", text=entry.text, occurred_on=entry.occurred_on or existing_date or date.today(),
                      message_id=None, dialog_id=None)
    else:
        message = conn.execute(
            "SELECT dialog_id, created_at FROM messages WHERE owner_id = %s AND id = %s FOR KEY SHARE",
            (owner, entry.message_id),
        ).fetchone()
        if message is None:
            raise Problem("not_found")
        source = dict(kind="message", text=None, occurred_on=message["created_at"].date(),
                      message_id=entry.message_id, dialog_id=message["dialog_id"])
    match = next((base for base in previous if source_signature(base) == source_signature(source)), None)
    if match is not None:
        return match
    return conn.execute(
        """INSERT INTO portrait_sources (owner_id, kind, text, occurred_on, message_id, dialog_id)
           VALUES (%(owner)s, %(kind)s, %(text)s, %(occurred_on)s, %(message_id)s, %(dialog_id)s)
           RETURNING id, kind, text, occurred_on, message_id, dialog_id""", {**source, "owner": owner},
    ).fetchone()


def resolve_sources(conn, owner: UUID, entries, previous):
    sources = [resolve_source(conn, owner, entry, previous) for entry in entries]
    if len({source['id'] for source in sources}) != len(sources) or len({source_signature(s) for s in sources}) != len(sources):
        raise Problem("portrait_duplicate_source")
    return sources


def require_evidence(origin, sources):
    if origin != "direct_statement" and not any(source["kind"] == "manual" or source["message_id"] for source in sources):
        raise Problem("portrait_evidence_required")


def apply_sources(conn, owner: UUID, item_id: UUID, sources):
    conn.execute("DELETE FROM portrait_item_sources WHERE owner_id = %s AND item_id = %s", (owner, item_id))
    for position, source in enumerate(sources):
        conn.execute(
            "INSERT INTO portrait_item_sources (owner_id, item_id, source_id, position) VALUES (%s, %s, %s, %s)",
            (owner, item_id, source["id"], position),
        )
    prune_sources(conn, owner)


def prune_sources(conn, owner: UUID):
    conn.execute(
        """DELETE FROM portrait_sources b WHERE b.owner_id = %s AND NOT EXISTS (
               SELECT 1 FROM portrait_item_sources s WHERE (s.owner_id, s.source_id) = (b.owner_id, b.id)
           )""", (owner,),
    )


def check_topic(conn, owner: UUID, topic_id: UUID | None):
    if topic_id is not None:
        interests.get_topic(conn, owner, topic_id)


def create(db: Database, owner: UUID, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        return create_locked(conn, owner, fields)


def create_locked(conn, owner: UUID, fields):
    check_topic(conn, owner, fields.topic_id)
    sources = resolve_sources(conn, owner, fields.sources, [])
    require_evidence(fields.origin, sources)
    values = {field: getattr(fields, field) for field in ITEM_FIELDS}
    row = conn.execute(
        """INSERT INTO portrait_items (owner_id, kind, content, origin, actuality, arguments, conditions, valid_from, valid_until, topic_id)
           VALUES (%(owner)s,%(kind)s,%(content)s,%(origin)s,%(actuality)s,%(arguments)s,%(conditions)s,%(valid_from)s,%(valid_until)s,%(topic_id)s)
           RETURNING id""", {**values, "owner": owner},
    ).fetchone()
    apply_sources(conn, owner, row["id"], sources)
    result = detail(conn, owner, row["id"])
    record(conn, owner, result, "created", reason=fields.reason)
    return result


def edit(db: Database, owner: UUID, item_id: UUID, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        return edit_locked(conn, owner, item_id, fields)


def edit_locked(conn, owner: UUID, item_id: UUID, fields):
    item = detail(conn, owner, item_id)
    check_version(item, fields.version)
    previous = {field: item[field] for field in ITEM_FIELDS}
    updates = fields.model_dump(exclude_unset=True, exclude={"version", "reason", "sources"})
    try:
        values = PortraitFields.model_validate({**previous, **updates}).model_dump()
    except ValidationError:
        raise Problem("invalid_request") from None
    check_topic(conn, owner, values["topic_id"])
    sources = resolve_sources(conn, owner, fields.sources, item["sources"]) if "sources" in fields.model_fields_set else item["sources"]
    if values == previous and [source["id"] for source in sources] == [source["id"] for source in item["sources"]]:
        return item
    require_evidence(values["origin"], sources)
    conn.execute(
        """UPDATE portrait_items SET kind = %(kind)s, content = %(content)s, origin = %(origin)s, actuality = %(actuality)s,
               arguments = %(arguments)s, conditions = %(conditions)s, valid_from = %(valid_from)s, valid_until = %(valid_until)s,
               topic_id = %(topic_id)s, confirmation = 'unconfirmed', reviewed_at = NULL,
               version = version + 1, updated_at = clock_timestamp()
           WHERE owner_id = %(owner)s AND id = %(item)s""", {**values, "owner": owner, "item": item_id},
    )
    apply_sources(conn, owner, item_id, sources)
    result = detail(conn, owner, item_id)
    record(conn, owner, result, "edited", snapshot(item), fields.reason)
    return result


def review(db: Database, owner: UUID, item_id: UUID, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        item = detail(conn, owner, item_id)
        check_version(item, fields.version)
        if item["origin"] != "hypothesis":
            raise Problem("portrait_review_requires_hypothesis")
        if item["confirmation"] == fields.confirmation:
            return item
        if fields.confirmation == "confirmed":
            require_evidence(item["origin"], item["sources"])
        conn.execute(
            """UPDATE portrait_items SET confirmation = %s, reviewed_at = clock_timestamp(),
                   version = version + 1, updated_at = clock_timestamp() WHERE owner_id = %s AND id = %s""",
            (fields.confirmation, owner, item_id),
        )
        result = detail(conn, owner, item_id)
        record(conn, owner, result, "reviewed", snapshot(item), fields.reason)
        return result


def bump_version(conn, owner: UUID, item_id: UUID):
    conn.execute("UPDATE portrait_items SET version = version + 1, updated_at = clock_timestamp() WHERE owner_id = %s AND id = %s",
                 (owner, item_id))


def record_link_change(conn, owner: UUID, item, target, action):
    for previous in (item, target):
        bump_version(conn, owner, previous["id"])
        record(conn, owner, detail(conn, owner, previous["id"]), action, snapshot(previous))
    return detail(conn, owner, item["id"])


def add_link(db: Database, owner: UUID, item_id: UUID, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        item = detail(conn, owner, item_id)
        check_version(item, fields.version)
        if fields.target_id == item_id:
            raise Problem("portrait_self_link")
        target = detail(conn, owner, fields.target_id)
        link = conn.execute(
            """INSERT INTO portrait_links (owner_id, from_id, to_id, kind) VALUES (%s, %s, %s, %s)
               ON CONFLICT DO NOTHING RETURNING id""", (owner, item_id, fields.target_id, fields.kind),
        ).fetchone()
        if link is None:
            return item
        return record_link_change(conn, owner, item, target, "link_added")


def remove_link(db: Database, owner: UUID, item_id: UUID, link_id: UUID, version: int):
    with db.connect() as conn:
        lock_owner(conn, owner)
        item = detail(conn, owner, item_id)
        check_version(item, version)
        link = next((link for link in item["links"] if link["id"] == link_id), None)
        if link is None:
            raise Problem("not_found")
        other_id = link["to_id"] if link["from_id"] == item_id else link["from_id"]
        target = detail(conn, owner, other_id)
        conn.execute("DELETE FROM portrait_links WHERE owner_id = %s AND id = %s", (owner, link_id))
        return record_link_change(conn, owner, item, target, "link_removed")


def redact_links(value, item_id: UUID):
    if value is not None:
        links = [link for link in value["links"] if str(item_id) not in (str(link["from_id"]), str(link["to_id"]))]
        if len(links) != len(value["links"]):
            return {**value, "links": links, "redacted_links": True}
    return value


def erase_orphaned_source_history(conn, owner, source_ids):
    if not source_ids:
        return set()
    retained = {str(row['id']) for row in conn.execute(
        "SELECT id FROM portrait_sources WHERE owner_id=%s AND id=ANY(%s::uuid[])", (owner, list(source_ids)))}
    orphaned = list(set(source_ids) - retained)
    if not orphaned:
        return set()
    from .discussion import erase_for_essays
    dependent = [row['essay_id'] for row in conn.execute("""SELECT DISTINCT c.essay_id FROM reading_context c
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.snapshot->'sources','[]'::jsonb)) s
        WHERE c.owner_id=%s AND s->>'id'=ANY(%s::text[])""", (owner, orphaned))]
    erase_for_essays(conn, owner, dependent)
    if dependent:
        conn.execute('DELETE FROM reading_essays WHERE owner_id=%s AND id=ANY(%s::uuid[])', (owner, dependent))
    # A formerly shared source may survive only in another item's old versions.
    # Discard those versions, including their reasons and derived values.
    removed = conn.execute("""DELETE FROM portrait_history h WHERE h.owner_id=%s AND (
        EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(h.previous->'sources','[]'::jsonb)) s
                WHERE s->>'id'=ANY(%s::text[])) OR
        EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(h.current->'sources','[]'::jsonb)) s
                WHERE s->>'id'=ANY(%s::text[]))) RETURNING item_id,version""",
        (owner, orphaned, orphaned)).fetchall()
    return {(row['item_id'], row['version']) for row in removed}


def delete(db: Database, owner: UUID, item_id: UUID, version: int):
    with db.connect() as conn:
        lock_owner(conn, owner)
        return delete_locked(conn, owner, item_id, version)


def delete_locked(conn, owner: UUID, item_id: UUID, version: int):
    from .discussion import erase_for_essays
    item = detail(conn, owner, item_id)
    check_version(item, version)
    essays = conn.execute("SELECT essay_id FROM reading_context WHERE owner_id=%s AND item_id=%s",
                          (owner, item_id)).fetchall()
    erase_for_essays(conn, owner, [row["essay_id"] for row in essays])
    neighbors = {link["to_id"] if link["from_id"] == item_id else link["from_id"] for link in item["links"]}
    previous = {other: redact_links(snapshot(detail(conn, owner, other)), item_id) for other in neighbors}
    source_ids = [row['id'] for row in conn.execute("""SELECT DISTINCT s->>'id' AS id FROM portrait_history h
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(h.previous->'sources','[]'::jsonb) ||
            coalesce(h.current->'sources','[]'::jsonb)) s
        WHERE h.owner_id=%s AND h.item_id=%s""", (owner, item_id)) if row['id']]
    source_ids.extend(str(source['id']) for source in item['sources'])
    conn.execute("DELETE FROM portrait_items WHERE owner_id = %s AND id = %s", (owner, item_id))
    prune_sources(conn, owner)
    removed_versions = erase_orphaned_source_history(conn, owner, list(set(source_ids)))
    refs = {"owner": owner, "from_ref": Jsonb([{"from_id": str(item_id)}]), "to_ref": Jsonb([{"to_id": str(item_id)}])}
    rows = conn.execute(
        """SELECT item_id, version, previous, current FROM portrait_history WHERE owner_id = %(owner)s AND (
            previous->'links' @> %(from_ref)s OR previous->'links' @> %(to_ref)s OR
            current->'links' @> %(from_ref)s OR current->'links' @> %(to_ref)s
        )""", refs,
    )
    for row in rows:
        old = redact_links(row["previous"], item_id)
        new = redact_links(row["current"], item_id)
        conn.execute(
            "UPDATE portrait_history SET previous = %s, current = %s WHERE owner_id = %s AND item_id = %s AND version = %s",
            (Jsonb(old) if old is not None else None, Jsonb(new), owner, row["item_id"], row["version"]),
        )
    for other in neighbors:
        bump_version(conn, owner, other)
        current = detail(conn, owner, other)
        record(conn, owner, current, "related_deleted", previous[other])
    for other in {item for item, _ in removed_versions} - neighbors:
        current = get_item(conn, owner, other)
        if (other, current['version']) in removed_versions:
            bump_version(conn, owner, other)
            record(conn, owner, detail(conn, owner, other), 'related_deleted')


def export(conn, owner: UUID):
    items = []
    for row in list_items(conn, owner):
        item_id = row["id"]
        items.append({**row, "sources": get_sources(conn, owner, item_id), "links": get_links(conn, owner, item_id),
                      "history": history(conn, owner, item_id)})
    return {"format_version": 1, "exported_at": datetime.now(timezone.utc), "items": items}
