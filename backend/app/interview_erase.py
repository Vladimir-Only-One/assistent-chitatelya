from . import portrait
from .db import lock_owner
from .interviews import session_row
from .portrait_contracts import ManualSource, MessageSource, PortraitFields


def restore_sources(conn, owner, item_id, values):
    previous = portrait.get_sources(conn, owner, item_id)
    ids = {str(row["id"]): row for row in previous}
    restored = []
    for source in values:
        if source["id"] in ids:
            restored.append(ids[source["id"]])
        elif source["kind"] == "manual":
            raw = ManualSource(kind="manual", text=source["text"], occurred_on=source["occurred_on"])
            restored.append(portrait.resolve_source(conn, owner, raw, previous))
        elif source["message_id"] and conn.execute("SELECT 1 FROM messages WHERE owner_id=%s AND id=%s",
                                                    (owner, source["message_id"])).fetchone():
            raw = MessageSource(kind="message", message_id=source["message_id"])
            restored.append(portrait.resolve_source(conn, owner, raw, previous))
        else:
            orphan = conn.execute(
                "INSERT INTO portrait_sources (owner_id, kind, occurred_on) VALUES (%s,'message',%s) RETURNING id",
                (owner, source["occurred_on"]),
            ).fetchone()
            restored.append(orphan)
    portrait.apply_sources(conn, owner, item_id, restored)


def restore_item(conn, owner, item_id, snapshot):
    # Removing a source must also remove readings derived from its earlier portrait version.
    from .discussion import erase_for_essays
    essays = conn.execute("SELECT essay_id FROM reading_context WHERE owner_id=%s AND item_id=%s",
                          (owner, item_id)).fetchall()
    erase_for_essays(conn, owner, [row["essay_id"] for row in essays])
    conn.execute("""DELETE FROM reading_essays e USING reading_context c
                    WHERE (e.owner_id,e.id)=(c.owner_id,c.essay_id) AND c.owner_id=%s AND c.item_id=%s""",
                 (owner, item_id))
    values = PortraitFields.model_validate({key: snapshot[key] for key in portrait.ITEM_FIELDS}).model_dump()
    topic = values["topic_id"]
    if topic and not conn.execute("SELECT 1 FROM interest_topics WHERE id=%s AND (owner_id IS NULL OR owner_id=%s)", (topic,owner)).fetchone():
        values["topic_id"] = None
    conn.execute(
        """UPDATE portrait_items SET kind=%(kind)s,content=%(content)s,origin=%(origin)s,actuality=%(actuality)s,
              arguments=%(arguments)s,conditions=%(conditions)s,valid_from=%(valid_from)s,valid_until=%(valid_until)s,
              topic_id=%(topic_id)s,confirmation=%(confirmation)s,reviewed_at=%(reviewed_at)s,
              version=version+1,updated_at=clock_timestamp() WHERE owner_id=%(owner)s AND id=%(item)s""",
        {**values, "confirmation": snapshot["confirmation"], "reviewed_at": snapshot["reviewed_at"], "owner": owner, "item": item_id},
    )
    restore_sources(conn, owner, item_id, snapshot["sources"])
    portrait.record(conn, owner, portrait.detail(conn, owner, item_id), "interview_source_removed")


def delete_session(db, owner, session_id):
    with db.connect() as conn:
        lock_owner(conn, owner)
        delete_session_locked(conn, owner, session_id)


def delete_session_locked(conn, owner, session_id):
    from .reading import erase_dialog_readings
    session_row(conn, owner, session_id)
    conn.execute("DELETE FROM discussion_links WHERE owner_id=%s AND session_id=%s", (owner, session_id))
    erase_dialog_readings(conn, owner, session_id)
    changes = conn.execute(
        """SELECT p.id, max(v.version) = p.version AS discard_current
           FROM portrait_interview_versions v JOIN portrait_items p ON (p.owner_id,p.id)=(v.owner_id,v.item_id)
           WHERE v.owner_id=%s AND v.session_id=%s GROUP BY p.id,p.version""", (owner, session_id),
    ).fetchall()
    conn.execute(
        """DELETE FROM portrait_history h USING portrait_interview_versions v
           WHERE v.owner_id=%s AND v.session_id=%s AND (h.owner_id,h.item_id,h.version)=(v.owner_id,v.item_id,v.version)""",
        (owner, session_id),
    )
    discarded = []
    for item in changes:
        if not item["discard_current"]:
            continue
        independent = conn.execute(
            "SELECT current FROM portrait_history WHERE owner_id=%s AND item_id=%s ORDER BY version DESC LIMIT 1",
            (owner, item["id"]),
        ).fetchone()
        if independent is None:
            discarded.append(item["id"])
        else:
            restore_item(conn, owner, item["id"], independent["current"])
    for item_id in discarded:
        version = portrait.get_item(conn, owner, item_id)["version"]
        portrait.delete_locked(conn, owner, item_id, version)
    conn.execute("DELETE FROM dialogs WHERE owner_id=%s AND id=%s AND purpose='interview'", (owner, session_id))
