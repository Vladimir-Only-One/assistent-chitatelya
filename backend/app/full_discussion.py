"""Separately consented, source-bound discussion turns. Each turn has its own preview."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints
from typing import Annotated
from psycopg.types.json import Jsonb

from . import ai_usage, discussion, full_reading as full
from .contracts import RequestBody
from .db import lock_owner
from .errors import Problem
from .full_reading_transport import DiscussionDraft, FixtureTransport, OpenAITransport, request


class Preview(RequestBody):
    essay_id: UUID
    paragraph: Annotated[int, Field(ge=0, le=59)]
    note_index: Annotated[int, Field(ge=0, le=23)] | None = None
    thread_id: UUID | None = None
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


def snapshot(conn, owner, book, fields, thread):
    essay, note, chunk = discussion.selection(conn, owner, fields.essay_id, fields.paragraph, fields.note_index)
    if essay["book_id"] != book:
        raise Problem("not_found")
    history = conn.execute("""SELECT id,snapshot,result FROM full_reading_discussion_turns
        WHERE owner_id=%s AND thread_id=%s AND essay_id=%s AND state='ready'
        ORDER BY created_at DESC LIMIT 4""", (owner, thread, fields.essay_id)).fetchall()[::-1]
    if fields.thread_id and not history:
        raise Problem("not_found")
    quote = (note or {}).get("quote")
    offset = max(0, chunk["content"].find(quote) - 600) if quote else 0
    data = {"essay_id": str(fields.essay_id), "paragraph": fields.paragraph, "note_index": fields.note_index,
            "question": fields.question, "thread_id": str(thread),
            "essay_text": essay["result"]["paragraphs"][fields.paragraph]["text"],
            "note": note["text"] if note else None,
            "source": {"id": str(chunk["id"]), "text": chunk["content"][offset:offset + 2400]},
            "history": [{"id": str(h["id"]), "question": h["snapshot"]["question"],
                         "reply": h["result"]["text"]} for h in history]}
    payload = request("discussion", data)
    if len(ai_usage.canonical("full_reading", full.MODEL, payload, full.OUTPUT["discussion"])) + 4096 > full.INPUT:
        raise Problem("ai_budget")
    version, cap, rates = ai_usage.load_price(full.MODEL, "responses")
    if cap < full.INPUT:
        raise Problem("ai_policy")
    return data | {"version": full.VERSION, "model": full.MODEL, "price_version": version,
                   "input_limit": full.INPUT, "output_limit": full.OUTPUT["discussion"],
                   "price_fingerprint": full.digest({k: str(v) for k, v in rates.items()}),
                   "steps": [{"kind": "discussion"}],
                   "reserve_usd": str(ai_usage.cost(full.INPUT, full.OUTPUT["discussion"], 0, rates))}


def prepare(db, owner, book, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        thread = fields.thread_id or uuid4()
        data = snapshot(conn, owner, book, fields, thread)
        turn, stamp = uuid4(), full.digest(data)
        conn.execute("""INSERT INTO full_reading_discussion_turns
            (id,owner_id,essay_id,thread_id,digest,snapshot,expires_at,state)
            VALUES (%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '30 minutes','prepared')""",
            (turn, owner, fields.essay_id, thread, stamp, Jsonb(data)))
        return {"id": turn, "thread_id": thread, "digest": stamp, "snapshot": data}


def row_for(conn, owner, book, turn, locked=False):
    row = conn.execute("""SELECT t.*,t.expires_at>clock_timestamp() AS fresh FROM full_reading_discussion_turns t
        JOIN reading_essays e ON (e.owner_id,e.id)=(t.owner_id,t.essay_id)
        WHERE t.owner_id=%s AND e.book_id=%s AND t.id=%s""" + (" FOR UPDATE OF t" if locked else ""),
        (owner, book, turn)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def validate(conn, row, book):
    data = row["snapshot"]
    fields = Preview(essay_id=row["essay_id"], paragraph=data["paragraph"], note_index=data["note_index"],
                     question=data["question"], thread_id=None)
    fresh = snapshot(conn, row["owner_id"], book, fields, row["thread_id"])
    if not row["fresh"] or full.digest(fresh) != row["digest"]:
        raise Problem("privacy_stale")


class Confirm(RequestBody):
    digest: full.Hash
    confirmed: bool
    execution: str = "fixture"


def send(db, owner, book, turn, fields, transport=None):
    if not fields.confirmed or fields.execution not in ("fixture", "live"):
        raise Problem("invalid_request")
    live = fields.execution == "live"
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = row_for(conn, owner, book, turn, True)
        if row["state"] != "prepared" or row["digest"] != fields.digest:
            raise Problem("conflict")
        if conn.execute("""SELECT 1 FROM full_reading_discussion_turns WHERE owner_id=%s
            AND thread_id=%s AND state IN ('sending','unknown')""", (owner, row["thread_id"])).fetchone():
            raise Problem("ai_usage_unknown")
        validate(conn, row, book)
        if live:
            full.live_approval(db.settings, row)
        conn.execute("UPDATE full_reading_discussion_turns SET state='sending' WHERE id=%s", (turn,))

    def check():
        with db.connect() as conn:
            current = row_for(conn, owner, book, turn)
            if current["state"] != "sending" or current["digest"] != fields.digest:
                raise Problem("ai_policy")
            validate(conn, current, book)
            full.live_approval(db.settings, current)

    try:
        payload = request("discussion", row["snapshot"])
        adapter = transport or (OpenAITransport(db.settings) if live else FixtureTransport())
        result = DiscussionDraft.model_validate(adapter.call("discussion", payload, plan_digest=fields.digest,
                                                              check=check, book_id=book))
        if str(result.chunk_id) != row["snapshot"]["source"]["id"] or result.quote not in row["snapshot"]["source"]["text"]:
            raise Problem("reading_invalid")
        with db.connect() as conn:
            lock_owner(conn, owner)
            current = row_for(conn, owner, book, turn, True)
            validate(conn, current, book)
            conn.execute("UPDATE full_reading_discussion_turns SET state='ready',result=%s WHERE id=%s",
                         (Jsonb(result.model_dump(mode="json")), turn))
        return {"id": turn, "thread_id": row["thread_id"], "result": result.model_dump(mode="json")}
    except Exception as error:
        with db.connect() as conn:
            conn.execute("""UPDATE full_reading_discussion_turns SET state=%s
                WHERE owner_id=%s AND id=%s AND state='sending'""", ("unknown" if live else "failed", owner, turn))
        if isinstance(error, Problem):
            raise
        raise Problem("reading_invalid") from None


def listing(db, owner, book, essay):
    with db.connect() as conn:
        from . import reading
        reading.row_for(conn, owner, book, essay)
        return conn.execute("""SELECT id,thread_id,state,snapshot,result,created_at
            FROM full_reading_discussion_turns WHERE owner_id=%s AND essay_id=%s
            AND state IN ('ready','unknown','sending') ORDER BY created_at""", (owner, essay)).fetchall()


def availability(db, owner, book, turn):
    with db.connect() as conn:
        row = row_for(conn, owner, book, turn)
        validate(conn, row, book)
        try:
            full.live_approval(db.settings, row)
            return {"live_available": True}
        except Problem:
            return {"live_available": False}


def remove_thread(db, owner, book, thread):
    with db.connect() as conn:
        lock_owner(conn, owner)
        exists = conn.execute("""SELECT 1 FROM full_reading_discussion_turns t JOIN reading_essays e
            ON (e.owner_id,e.id)=(t.owner_id,t.essay_id)
            WHERE t.owner_id=%s AND e.book_id=%s AND t.thread_id=%s LIMIT 1""", (owner, book, thread)).fetchone()
        if not exists:
            raise Problem("not_found")
        conn.execute("DELETE FROM full_reading_discussion_turns WHERE owner_id=%s AND thread_id=%s", (owner, thread))
