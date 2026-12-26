import hashlib
import json
from time import monotonic
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import ValidationError

from . import dialogs, portrait
from .db import Database, consume_request, lock_owner
from .errors import Problem
from .interview_context import bounded_messages, decide_topic, interview_context, opening
from .interview_model import FixtureInterview, OpenAIInterview, Result, Usage, generate
from .portrait_contracts import EditPortrait, NewPortrait


SESSION_FIELDS = """id, mode, scenario, use_portrait, goal, opening, status, state, version, created_at, updated_at,
    EXISTS (SELECT 1 FROM discussion_links l WHERE (l.owner_id,l.session_id)=(interview_sessions.owner_id,interview_sessions.id)) AS is_discussion"""
OP_FIELDS = """id, request_key, message_id, retry_of, status, error_code, correlation_id, model,
              input_tokens, output_tokens, total_tokens, duration_ms, created_at"""


def session_row(conn, owner: UUID, session_id: UUID):
    row = conn.execute(f"SELECT {SESSION_FIELDS} FROM interview_sessions WHERE owner_id = %s AND id = %s", (owner, session_id)).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def public_session(row):
    result = {key: value for key, value in row.items() if key != "state"}
    return {**result, "pending_permission": row["state"].get("pending"), "current_topic": row["state"].get("active_plan")}


def messages(conn, owner: UUID, session_id: UUID, *, recent=False):
    rows = conn.execute(
        """SELECT id, role, content, turn, created_at FROM messages WHERE owner_id = %s AND dialog_id = %s
           ORDER BY turn DESC, role ASC""" + (" LIMIT 12" if recent else ""), (owner, session_id),
    ).fetchall()
    return list(reversed(rows))


def view(conn, owner: UUID, row):
    session_id = row["id"]
    operations = conn.execute(f"SELECT {OP_FIELDS} FROM llm_operations WHERE owner_id = %s AND dialog_id = %s ORDER BY created_at, id",
                              (owner, session_id)).fetchall()
    events, reflections = [], []
    if row["mode"] == "free":
        events = conn.execute("""SELECT id,scenario,goal,created_at FROM interview_scenario_events
                                 WHERE owner_id=%s AND session_id=%s ORDER BY created_at,id""", (owner, session_id)).fetchall()
        reflections = conn.execute("""SELECT id,kind,content,created_at FROM interview_reflections
                                      WHERE owner_id=%s AND session_id=%s ORDER BY created_at,id""", (owner, session_id)).fetchall()
    return {"session": public_session(row), "messages": messages(conn, owner, session_id), "operations": operations,
            "scenario_events": events, "reflections": reflections}


def list_sessions(db, owner):
    with db.connect() as conn:
        return [public_session(row) for row in conn.execute(
            f"SELECT {SESSION_FIELDS} FROM interview_sessions WHERE owner_id = %s ORDER BY updated_at DESC, id", (owner,),
        )]


def create(db, owner, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        return create_locked(conn, owner, fields)


def create_locked(conn, owner, fields):
    fingerprint = creation_hash(fields)
    if fields.request_key:
        old = conn.execute("""SELECT id,creation_hash FROM interview_sessions
                              WHERE owner_id=%s AND creation_key=%s""", (owner, fields.request_key)).fetchone()
        if old:
            if old["creation_hash"] != fingerprint:
                raise Problem("request_key_conflict")
            return view(conn, owner, session_row(conn, owner, old["id"]))
    consume_request(conn, owner, "dialogs", 12)
    session_id = uuid4()
    use_portrait = fields.use_portrait if fields.use_portrait is not None else fields.mode == "interview"
    values = {"mode": fields.mode, "use_portrait": use_portrait, "goal": fields.goal or None}
    pool = interview_context(conn, owner, values)
    conn.execute("INSERT INTO dialogs (id, owner_id, title, purpose) VALUES (%s,%s,%s,'interview')",
                 (session_id, owner, "Интервью" if fields.mode == "interview" else "Свободная беседа"))
    conn.execute(
        """INSERT INTO interview_sessions (id, owner_id, mode, scenario, use_portrait, goal, opening,creation_key,creation_hash)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (session_id, owner, fields.mode, fields.scenario, use_portrait,
              values["goal"], opening(values, pool), fields.request_key, fingerprint if fields.request_key else None),
    )
    if fields.mode == "free":
        conn.execute("""INSERT INTO interview_scenario_events (owner_id,session_id,request_key,scenario,goal)
                        VALUES (%s,%s,%s,%s,%s)""", (owner, session_id, uuid4(), fields.scenario, values["goal"]))
    return view(conn, owner, session_row(conn, owner, session_id))


def creation_hash(fields):
    use_portrait = fields.use_portrait if fields.use_portrait is not None else fields.mode == "interview"
    data = [fields.mode, fields.scenario, fields.goal or None, use_portrait]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()

def read(db, owner, session_id):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        dialogs.expire_pending(conn, db, owner, session_id)
        return view(conn, owner, row)


def change_status(db, owner, session_id, status):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        if row["status"] == "completed":
            raise Problem("interview_completed")
        return set_status_locked(conn, owner, session_id, row, status)


def set_status_locked(conn, owner, session_id, row, status):
    if row["status"] != status:
        conn.execute("UPDATE interview_sessions SET status=%s, version=version+1, updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                     (status, owner, session_id))
    if status in ("paused", "completed"):
        code = "interview_completed" if status == "completed" else "interview_paused"
        conn.execute("""UPDATE llm_operations SET status='failed', error_code=%s, finished_at=clock_timestamp()
                      WHERE owner_id=%s AND dialog_id=%s AND status='pending'""", (code, owner, session_id))
    return view(conn, owner, session_row(conn, owner, session_id))


def free_status(db, owner, session_id, status):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        if row["mode"] != "free" or row["is_discussion"]:
            raise Problem("not_found")
        if status == "active" and row["status"] not in ("completed", "active"):
            raise Problem("conflict")
        return set_status_locked(conn, owner, session_id, row, status)


def change_scenario(db, owner, session_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        if row["mode"] != "free":
            raise Problem("not_found")
        old = conn.execute("""SELECT scenario,goal FROM interview_scenario_events
                              WHERE owner_id=%s AND session_id=%s AND request_key=%s""",
                           (owner, session_id, fields.request_key)).fetchone()
        if old:
            if (old["scenario"], old["goal"]) != (fields.scenario, fields.goal or None):
                raise Problem("request_key_conflict")
            return view(conn, owner, row)
        if row["status"] == "completed":
            raise Problem("interview_completed")
        if row["version"] != fields.version:
            raise Problem("interview_version_conflict", current_version=row["version"])
        conn.execute("""INSERT INTO interview_scenario_events (owner_id,session_id,request_key,scenario,goal)
                        VALUES (%s,%s,%s,%s,%s)""", (owner, session_id, fields.request_key, fields.scenario, fields.goal or None))
        state = dict(row["state"])
        state.pop("scenario_turn", None)
        conn.execute("""UPDATE interview_sessions SET scenario=%s,goal=%s,state=%s,version=version+1,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                     (fields.scenario, fields.goal or None, Jsonb(state), owner, session_id))
        conn.execute("""UPDATE llm_operations SET status='failed',error_code='interview_scenario_changed',
                        finished_at=clock_timestamp() WHERE owner_id=%s AND dialog_id=%s AND status='pending'""",
                     (owner, session_id))
        return view(conn, owner, session_row(conn, owner, session_id))


def save_reflection(db, owner, session_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        if row["mode"] != "free":
            raise Problem("not_found")
        old = conn.execute("""SELECT kind,content FROM interview_reflections
                              WHERE owner_id=%s AND session_id=%s AND request_key=%s""",
                           (owner, session_id, fields.request_key)).fetchone()
        if old and (old["kind"], old["content"]) != (fields.kind, fields.content):
            raise Problem("request_key_conflict")
        if not old:
            conn.execute("""INSERT INTO interview_reflections (owner_id,session_id,request_key,kind,content)
                            VALUES (%s,%s,%s,%s,%s)""", (owner, session_id, fields.request_key, fields.kind, fields.content))
        return view(conn, owner, row)


def remove_reflection(db, owner, session_id, reflection_id):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        if row["mode"] != "free":
            raise Problem("not_found")
        deleted = conn.execute("DELETE FROM interview_reflections WHERE owner_id=%s AND session_id=%s AND id=%s",
                               (owner, session_id, reflection_id))
        if not deleted.rowcount:
            raise Problem("not_found")
        return view(conn, owner, row)


def topic_decision(db, owner, session_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        dialogs.expire_pending(conn, db, owner, session_id)
        if fields.version != row["version"]:
            raise Problem("interview_version_conflict", current_version=row["version"])
        if row["status"] == "paused":
            raise Problem("interview_paused")
        if row["status"] == "completed":
            raise Problem("interview_completed")
        if row["mode"] != "interview" or pending(conn, owner, session_id):
            raise Problem("conflict")
        state = row["state"]
        if (fields.decision != "skip" and not state.get("pending")) or (fields.decision == "skip" and not (state.get("pending") or state.get("active_plan"))):
            raise Problem("conflict")
        save_state(conn, owner, session_id, decide_topic(state, fields.decision))
        return view(conn, owner, session_row(conn, owner, session_id))


def pending(conn, owner, session_id):
    return conn.execute("SELECT 1 FROM llm_operations WHERE owner_id=%s AND dialog_id=%s AND status='pending'", (owner, session_id)).fetchone()


def save_state(conn, owner, session_id, state):
    conn.execute("UPDATE interview_sessions SET state=%s, version=version+1, updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                 (Jsonb(state), owner, session_id))


def reserve(db, owner, session_id, fields, correlation):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = session_row(conn, owner, session_id)
        dialogs.expire_pending(conn, db, owner, session_id)
        old = conn.execute(
            """SELECT o.id, o.dialog_id, o.retry_of, m.content FROM llm_operations o
               JOIN messages m ON (m.owner_id,m.dialog_id,m.id)=(o.owner_id,o.dialog_id,o.message_id)
               WHERE o.owner_id=%s AND o.request_key=%s""", (owner, fields.request_key),
        ).fetchone()
        if old is not None:
            if old["dialog_id"] != session_id or old["retry_of"] != fields.retry_of or (fields.content is not None and old["content"] != fields.content):
                raise Problem("request_key_conflict")
            return old["id"], None
        if row["status"] == "paused":
            raise Problem("interview_paused")
        if row["status"] == "completed":
            raise Problem("interview_completed")
        if row["state"].get("pending"):
            raise Problem("interview_permission_pending")
        if pending(conn, owner, session_id):
            raise Problem("conflict")
        count = conn.execute("SELECT count(*) AS pending FROM llm_operations WHERE owner_id=%s AND status='pending' AND created_at>now()-(%s*interval '1 second')",
                             (owner, db.settings.llm_pending_seconds)).fetchone()["pending"]
        if count >= db.settings.chat_max_pending:
            raise Problem("local_limit")
        consume_request(conn, owner, "chat", db.settings.chat_requests_per_minute)
        if fields.retry_of:
            message = dialogs.retry_target(conn, db, owner, session_id, fields.retry_of)
        else:
            if len(fields.content) > db.settings.chat_max_chars:
                raise Problem("invalid_request")
            message = conn.execute(
                """INSERT INTO messages (owner_id, dialog_id, role, content, turn)
                   SELECT %s,%s,'user',%s,COALESCE(MAX(turn),0)+1 FROM messages WHERE owner_id=%s AND dialog_id=%s
                   RETURNING id, turn, content""", (owner, session_id, fields.content, owner, session_id),
            ).fetchone()
        operation = conn.execute(
            """INSERT INTO llm_operations (request_key,correlation_id,owner_id,dialog_id,message_id,retry_of,status)
               VALUES (%s,%s,%s,%s,%s,%s,'pending') RETURNING id""",
            (fields.request_key, correlation, owner, session_id, message["id"], fields.retry_of),
        ).fetchone()
        stream = [entry for entry in messages(conn, owner, session_id, recent=True) if entry["turn"] <= message["turn"]]
        if not any(entry["id"] == message["id"] for entry in stream):
            stream.append({**message, "role": "user"})
        from .discussion import context_for
        context = interview_context(conn, owner, row, message["content"])
        discussion = context_for(conn, owner, session_id)
        if discussion:
            context["discussion"] = discussion
        return operation["id"], (row, message, bounded_messages(stream, db.settings.chat_history_chars), context)


def add_candidates(conn, owner, session_id, candidates):
    for candidate in candidates:
        evidence = sorted(str(value) for value in candidate.evidence_ids)
        if conn.execute("SELECT 1 FROM discussion_links WHERE owner_id=%s AND session_id=%s", (owner, session_id)).fetchone():
            previous = conn.execute("""SELECT c.proposal, array_agg(e.message_id::text) AS evidence
                FROM interview_candidates c JOIN interview_candidate_evidence e
                  ON (e.owner_id,e.session_id,e.candidate_id)=(c.owner_id,c.session_id,c.id)
                WHERE c.owner_id=%s AND c.session_id=%s GROUP BY c.id,c.proposal""", (owner, session_id)).fetchall()
            normalized = " ".join(candidate.content.casefold().split())
            if any(" ".join(row["proposal"]["content"].casefold().split()) == normalized
                   and row["proposal"]["target_id"] == (str(candidate.target_id) if candidate.target_id else None)
                   and set(evidence) <= set(row["evidence"]) for row in previous):
                continue
        identity = "|".join([candidate.kind, str(candidate.target_id or ""), *evidence])
        key = hashlib.sha256(identity.encode()).hexdigest()
        inserted = conn.execute(
            """INSERT INTO interview_candidates (owner_id,session_id,fingerprint,proposal)
               VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
            (owner, session_id, key, Jsonb(candidate.model_dump(mode="json", exclude={"evidence_ids"}))),
        ).fetchone()
        if inserted:
            for message_id in evidence:
                conn.execute(
                    "INSERT INTO interview_candidate_evidence (owner_id,session_id,candidate_id,message_id) VALUES (%s,%s,%s,%s)",
                    (owner, session_id, inserted["id"], message_id),
                )


def finish(db, owner, session_id, operation_id, message, result: Result | None, usage, failure, duration):
    with db.connect() as conn:
        lock_owner(conn, owner)
        session_row(conn, owner, session_id)
        dialogs.expire_pending(conn, db, owner, session_id)
        updated = conn.execute("""UPDATE llm_operations SET status=%s,error_code=%s,model=%s,duration_ms=%s,
               input_tokens=%s,output_tokens=%s,total_tokens=%s,finished_at=clock_timestamp()
               WHERE owner_id=%s AND dialog_id=%s AND id=%s AND status='pending'""",
            ("failed" if failure else "succeeded", failure, usage.model, duration,
             usage.input_tokens if usage.measured else None, usage.output_tokens if usage.measured else None,
             usage.total_tokens if usage.measured else None, owner, session_id, operation_id))
        if updated.rowcount and result is not None:
            conn.execute("""INSERT INTO messages (owner_id,dialog_id,role,content,turn,operation_id)
                          VALUES (%s,%s,'assistant',%s,%s,%s)""", (owner, session_id, result.text, message["turn"], operation_id))
            save_state(conn, owner, session_id, result.state)
            add_candidates(conn, owner, session_id, result.candidates)


def send(db, provider, owner, session_id, fields, correlation):
    operation_id, reserved = reserve(db, owner, session_id, fields, correlation)
    if reserved is not None:
        row, message, stream, context = reserved
        def check_active():
            with db.connect() as conn:
                session_row(conn, owner, session_id)
                operation = conn.execute(
                    "SELECT status, error_code FROM llm_operations WHERE owner_id=%s AND dialog_id=%s AND id=%s",
                    (owner, session_id, operation_id),
                ).fetchone()
                if operation is None:
                    raise Problem("not_found")
                if operation["status"] != "pending":
                    raise Problem(operation["error_code"] or "conflict")

        usage = Usage(check_active=check_active)
        started = monotonic()
        result, failure = None, None
        try:
            selected_provider = FixtureInterview() if (context.get("discussion") or row["mode"] == "free") and isinstance(provider, OpenAIInterview) else provider
            result = generate(selected_provider, usage, row, stream, context)
        except Problem as error:
            failure = error.code
        finish(db, owner, session_id, operation_id, message, result, usage, failure, round((monotonic() - started) * 1000))
    output = read(db, owner, session_id)
    operation = next((entry for entry in output["operations"] if entry["id"] == operation_id), None)
    if operation is None:
        raise Problem("not_found")
    if operation["status"] == "failed":
        raise Problem(operation["error_code"], operation_id=str(operation_id))
    return output, operation["status"]


def candidate_rows(conn, owner, session_id, candidate_id=None):
    rows = conn.execute(
        """SELECT id, version, status, proposal, result_id, created_at, reviewed_at FROM interview_candidates
           WHERE owner_id=%s AND session_id=%s AND (%s::uuid IS NULL OR id=%s) ORDER BY created_at, id""",
        (owner, session_id, candidate_id, candidate_id),
    ).fetchall()
    for row in rows:
        row["evidence"] = conn.execute(
            """SELECT m.id, m.content, m.created_at FROM interview_candidate_evidence e
               JOIN messages m ON (m.owner_id,m.dialog_id,m.id)=(e.owner_id,e.session_id,e.message_id)
               WHERE e.owner_id=%s AND e.session_id=%s AND e.candidate_id=%s AND m.role='user' ORDER BY m.turn""",
            (owner, session_id, row["id"]),
        ).fetchall()
    return rows


def candidates(db, owner, session_id):
    with db.connect() as conn:
        session_row(conn, owner, session_id)
        return candidate_rows(conn, owner, session_id)


def accept_candidate(conn, owner, candidate, fields):
    proposal = candidate["proposal"]
    values = {key: proposal[key] for key in ("content", "kind", "origin", "conditions", "valid_from", "valid_until")}
    values.update(fields.model_dump(exclude_unset=True, include=set(values)))
    if not candidate["evidence"]:
        raise Problem("portrait_evidence_required")
    values["sources"] = [{"kind": "message", "message_id": source["id"]} for source in candidate["evidence"]]
    values["reason"] = "Принято владельцем из интервью"
    try:
        if fields.as_new or not proposal["target_id"]:
            return portrait.create_locked(conn, owner, NewPortrait.model_validate(values))["id"]
        target = UUID(proposal["target_id"])
        current = portrait.detail(conn, owner, target)
        version = fields.target_version or proposal["target_version"]
        if current["version"] != version:
            raise Problem("interview_source_conflict", current_version=current["version"])
        message_ids = {source["message_id"] for source in values["sources"]}
        previous = [{"kind": "existing", "source_id": source["id"]} for source in current["sources"]
                    if source["message_id"] not in message_ids]
        values["sources"].extend(previous[:3 - len(values["sources"])])
        return portrait.edit_locked(conn, owner, target, EditPortrait.model_validate({**values, "version": version}))["id"]
    except ValidationError:
        raise Problem("invalid_request") from None


def review_candidate(db, owner, session_id, candidate_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        session_row(conn, owner, session_id)
        rows = candidate_rows(conn, owner, session_id, candidate_id)
        if not rows:
            raise Problem("not_found")
        candidate = rows[0]
        if candidate["version"] != fields.version or candidate["status"] != "pending":
            raise Problem("interview_version_conflict", current_version=candidate["version"])
        accepted = fields.decision == "accept"
        target = accept_candidate(conn, owner, candidate, fields) if accepted else None
        conn.execute("""UPDATE interview_candidates SET status=%s,result_id=%s,version=version+1,reviewed_at=clock_timestamp()
                      WHERE owner_id=%s AND session_id=%s AND id=%s""",
                     ("accepted" if accepted else "rejected", target, owner, session_id, candidate_id))
        return candidate_rows(conn, owner, session_id, candidate_id)[0]
