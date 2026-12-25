from dataclasses import dataclass
from time import monotonic
from uuid import UUID

from .contracts import SendMessage
from .db import Database, consume_request, lock_owner
from .errors import Problem
from .llm import Completion, LLM, Turn

DIALOG_FIELDS = "id, title, created_at, updated_at"
OP_FIELDS = """id, message_id, retry_of, correlation_id, model, status, error_code,
               input_tokens, output_tokens, total_tokens, duration_ms, created_at"""
# Historical migration checks also open technical dialogs before purpose exists.
TECHNICAL = "(to_jsonb(d)->>'purpose') IS DISTINCT FROM 'interview'"


@dataclass(frozen=True)
class Generation:
    operation_id: UUID
    message_turn: int
    input: list[Turn]


def get_dialog(conn, owner: UUID, dialog_id: UUID, *, lock: bool = False):
    suffix = " FOR UPDATE" if lock else ""
    row = conn.execute(
        f"SELECT {DIALOG_FIELDS} FROM dialogs d WHERE owner_id = %s AND id = %s AND {TECHNICAL}{suffix}",
        (owner, dialog_id),
    ).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def list_dialogs(db: Database, owner: UUID):
    with db.connect() as conn:
        return conn.execute(
            f"SELECT {DIALOG_FIELDS} FROM dialogs d WHERE owner_id = %s AND {TECHNICAL} ORDER BY updated_at DESC, id", (owner,),
        ).fetchall()


def create_dialog(db: Database, owner: UUID, title: str):
    with db.connect() as conn:
        consume_request(conn, owner, "dialogs", 12)
        return conn.execute(
            f"INSERT INTO dialogs (owner_id, title) VALUES (%s, %s) RETURNING {DIALOG_FIELDS}", (owner, title),
        ).fetchone()


def delete_dialog(db: Database, owner: UUID, dialog_id: UUID) -> None:
    with db.connect() as conn:
        from .reading import erase_dialog_readings
        lock_owner(conn, owner)
        get_dialog(conn, owner, dialog_id)
        erase_dialog_readings(conn, owner, dialog_id)
        deleted = conn.execute(f"DELETE FROM dialogs d WHERE owner_id = %s AND id = %s AND {TECHNICAL}", (owner, dialog_id))
        if not deleted.rowcount:
            raise Problem("not_found")


def expire_pending(conn, db: Database, owner: UUID, dialog_id: UUID) -> None:
    conn.execute(
        """UPDATE llm_operations
           SET status = 'failed', error_code = 'llm_interrupted', finished_at = now(),
               duration_ms = (EXTRACT(EPOCH FROM (now() - created_at)) * 1000)::integer
           WHERE owner_id = %s AND dialog_id = %s AND status = 'pending'
               AND created_at <= now() - (%s * interval '1 second')""",
        (owner, dialog_id, db.settings.llm_pending_seconds),
    )


def read_history(db: Database, owner: UUID, dialog_id: UUID):
    with db.connect() as conn:
        get_dialog(conn, owner, dialog_id, lock=True)
        expire_pending(conn, db, owner, dialog_id)
        messages = conn.execute(
            """SELECT id, role, content, turn, created_at, operation_id FROM messages
               WHERE owner_id = %s AND dialog_id = %s ORDER BY turn, role DESC""",
            (owner, dialog_id),
        ).fetchall()
        operations = conn.execute(
            f"""SELECT {OP_FIELDS} FROM llm_operations
                WHERE owner_id = %s AND dialog_id = %s ORDER BY created_at, id""",
            (owner, dialog_id),
        ).fetchall()
    return {"messages": messages, "operations": operations,
            "max_chars": db.settings.chat_max_chars, "max_attempts": db.settings.chat_max_attempts}


def prior_turns(conn, owner: UUID, dialog_id: UUID, target: dict, budget: int) -> list[Turn]:
    rows = conn.execute(
        """SELECT u.content AS question, a.content AS answer
           FROM messages u JOIN messages a USING (owner_id, dialog_id, turn)
           WHERE u.owner_id = %s AND u.dialog_id = %s AND u.turn < %s
               AND u.role = 'user' AND a.role = 'assistant'
           ORDER BY u.turn DESC LIMIT 10""",
        (owner, dialog_id, target["turn"]),
    )
    turns: list[Turn] = []
    for row in rows:
        budget -= len(row["question"]) + len(row["answer"])
        if budget < 0:
            break
        turns.extend([{"role": "assistant", "content": row["answer"]}, {"role": "user", "content": row["question"]}])
    turns.reverse()
    turns.append({"role": "user", "content": target["content"]})
    return turns


def retry_target(conn, db: Database, owner: UUID, dialog_id: UUID, prior_id: UUID):
    previous = conn.execute(
        """SELECT message_id, status FROM llm_operations
           WHERE owner_id = %s AND dialog_id = %s AND id = %s""", (owner, dialog_id, prior_id),
    ).fetchone()
    if previous is None:
        raise Problem("not_found")
    if previous["status"] != "failed":
        raise Problem("conflict")
    prior = conn.execute(
        """SELECT id, status FROM llm_operations WHERE owner_id = %s AND dialog_id = %s AND message_id = %s
           ORDER BY created_at DESC, id DESC""", (owner, dialog_id, previous["message_id"]),
    ).fetchall()
    if prior[0]["id"] != prior_id or len(prior) >= db.settings.chat_max_attempts:
        raise Problem("conflict")
    return conn.execute(
        "SELECT id, content, turn FROM messages WHERE owner_id = %s AND dialog_id = %s AND id = %s",
        (owner, dialog_id, previous["message_id"]),
    ).fetchone()


def reserve_generation(db: Database, owner: UUID, dialog_id: UUID, fields: SendMessage, correlation_id: UUID):
    with db.connect() as conn:
        lock_owner(conn, owner)
        get_dialog(conn, owner, dialog_id, lock=True)
        expire_pending(conn, db, owner, dialog_id)
        replay = conn.execute(
            """SELECT o.id, o.dialog_id, o.retry_of, m.content FROM llm_operations o
               JOIN messages m ON (m.owner_id, m.dialog_id, m.id) = (o.owner_id, o.dialog_id, o.message_id)
               WHERE o.owner_id = %s AND o.request_key = %s""", (owner, fields.request_key),
        ).fetchone()
        if replay:
            if (replay["dialog_id"] != dialog_id or replay["retry_of"] != fields.retry_of
                    or (fields.content is not None and replay["content"] != fields.content)):
                raise Problem("request_key_conflict")
            return replay["id"], None
        if conn.execute(
            "SELECT id FROM llm_operations WHERE owner_id = %s AND dialog_id = %s AND status = 'pending'",
            (owner, dialog_id),
        ).fetchone():
            raise Problem("conflict")
        active = conn.execute(
            """SELECT count(*) AS pending FROM llm_operations WHERE owner_id = %s AND status = 'pending'
               AND created_at > now() - (%s * interval '1 second')""",
            (owner, db.settings.llm_pending_seconds),
        ).fetchone()["pending"]
        if active >= db.settings.chat_max_pending:
            raise Problem("local_limit")

        consume_request(conn, owner, "chat", db.settings.chat_requests_per_minute)
        if fields.retry_of is not None:
            target = retry_target(conn, db, owner, dialog_id, fields.retry_of)
        else:
            if len(fields.content) > db.settings.chat_max_chars:
                raise Problem("invalid_request")
            target = conn.execute(
                """INSERT INTO messages (owner_id, dialog_id, role, content, turn)
                   SELECT %s, %s, 'user', %s, COALESCE(max(turn), 0) + 1 FROM messages
                   WHERE owner_id = %s AND dialog_id = %s RETURNING id, turn, content""",
                (owner, dialog_id, fields.content, owner, dialog_id),
            ).fetchone()

        operation = conn.execute(
            """INSERT INTO llm_operations
                   (request_key, correlation_id, owner_id, dialog_id, message_id, retry_of, model, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'pending') RETURNING id""",
            (fields.request_key, correlation_id, owner, dialog_id, target["id"], fields.retry_of,
             db.settings.openai_model.strip() or None),
        ).fetchone()
        conn.execute("UPDATE dialogs SET updated_at = now() WHERE id = %s AND owner_id = %s", (dialog_id, owner))
        turns = prior_turns(conn, owner, dialog_id, target, db.settings.chat_history_chars)
        return operation["id"], Generation(operation["id"], target["turn"], turns)


def finish_generation(
    db: Database, owner: UUID, dialog_id: UUID, generation: Generation,
    result: Completion | None, error_code: str | None, duration_ms: int,
) -> None:
    with db.connect() as conn:
        get_dialog(conn, owner, dialog_id, lock=True)
        expire_pending(conn, db, owner, dialog_id)
        updated = conn.execute(
            """UPDATE llm_operations SET status = %s, error_code = %s, duration_ms = %s, finished_at = now(),
                   model = COALESCE(%s, model), input_tokens = %s, output_tokens = %s, total_tokens = %s
               WHERE owner_id = %s AND dialog_id = %s AND id = %s AND status = 'pending'""",
            ("failed" if error_code else "succeeded", error_code, duration_ms,
             result.model if result else None, result.input_tokens if result else None,
             result.output_tokens if result else None, result.total_tokens if result else None,
             owner, dialog_id, generation.operation_id),
        )
        if updated.rowcount and result is not None and error_code is None:
            conn.execute(
                """INSERT INTO messages (owner_id, dialog_id, role, content, turn, operation_id)
                   VALUES (%s,%s,'assistant',%s,%s,%s)""",
                (owner, dialog_id, result.text, generation.message_turn, generation.operation_id),
            )


def send_message(db: Database, llm: LLM, owner: UUID, dialog_id: UUID, fields: SendMessage, correlation_id: UUID):
    operation_id, generation = reserve_generation(db, owner, dialog_id, fields, correlation_id)
    if generation is not None:
        started = monotonic()
        result, error = None, None
        try:
            result = llm.answer(generation.input)
            error = result.error_code
        except Problem as failure:
            error = failure.code
        finish_generation(db, owner, dialog_id, generation, result, error, round((monotonic() - started) * 1000))
    history = read_history(db, owner, dialog_id)
    operation = next((entry for entry in history["operations"] if entry["id"] == operation_id), None)
    if operation is None:
        raise Problem("not_found")
    return operation, history
