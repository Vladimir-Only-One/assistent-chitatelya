from uuid import UUID

from . import interviews, reading
from .db import lock_owner
from .errors import Problem
from .interview_contracts import NewSession


def selection(conn, owner, essay_id, paragraph, note_index=None):
    row = conn.execute("""SELECT id,book_id,run_id,settings,result,status FROM reading_essays
                          WHERE owner_id=%s AND id=%s""", (owner, essay_id)).fetchone()
    if not row:
        raise Problem("not_found")
    if row["status"] != "ready" or not row["result"]:
        raise Problem("conflict")
    result = row["result"]
    paragraphs = result["paragraphs"]
    if paragraph < 0 or paragraph >= len(paragraphs):
        raise Problem("invalid_request")
    note = None
    if note_index is not None:
        notes = result["notes"]
        if note_index < 0 or note_index >= len(notes) or notes[note_index]["paragraph"] != paragraph:
            raise Problem("invalid_request")
        note = notes[note_index]
    sources = paragraphs[paragraph]["sources"]
    chunk_id = (note or {}).get("chunk_id") or (sources[0] if sources else None)
    if not chunk_id:
        raise Problem("invalid_request")
    chunk = conn.execute("""SELECT id,content FROM work_chunks WHERE owner_id=%s AND book_id=%s AND run_id=%s AND id=%s""",
                         (owner, row["book_id"], row["run_id"], UUID(str(chunk_id)))).fetchone()
    if not chunk:
        raise Problem("not_found")
    return row, note, chunk


def context_for(conn, owner, session_id):
    link = conn.execute("SELECT * FROM discussion_links WHERE owner_id=%s AND session_id=%s",
                        (owner, session_id)).fetchone()
    if not link:
        return None
    row, note, chunk = selection(conn, owner, link["essay_id"], link["paragraph"], link["note_index"])
    quote = (note or {}).get("quote")
    offset = chunk["content"].find(quote) if quote else 0
    start = max(0, offset - 600)
    reflection = conn.execute("""SELECT content FROM reading_reflections WHERE owner_id=%s AND session_id=%s
                                 AND kind='question' ORDER BY updated_at DESC LIMIT 1""", (owner, session_id)).fetchone()
    return {"essay_id": str(row["id"]), "essay_version": link["essay_version"], "run_version": row["settings"]["run_version"],
            "chunk_id": str(chunk["id"]), "author_text": chunk["content"][start:start + 2400],
            "essay_text": row["result"]["paragraphs"][link["paragraph"]]["text"][:1500],
            "essay_note": note["text"][:800] if note else None,
            "reader_question": reflection["content"] if reflection else None}


def start_locked(conn, owner, essay_id, paragraph, note_index, request_key, use_portrait):
    old = conn.execute("SELECT * FROM discussion_links WHERE owner_id=%s AND request_key=%s",
                       (owner, request_key)).fetchone()
    if old:
        if (old["essay_id"], old["paragraph"], old["note_index"]) != (essay_id, paragraph, note_index):
            raise Problem("request_key_conflict")
        return interviews.view(conn, owner, interviews.session_row(conn, owner, old["session_id"]))
    row, _, chunk = selection(conn, owner, essay_id, paragraph, note_index)
    session = interviews.create_locked(conn, owner, NewSession(mode="interview", use_portrait=use_portrait,
                                       goal="Обсуждение эссе", acknowledged=True))
    session_id = session["session"]["id"]
    conn.execute("UPDATE interview_sessions SET opening=%s WHERE owner_id=%s AND id=%s",
                 ("Как вы понимаете выбранную мысль? Вы можете возразить или попросить уточнение.", owner, session_id))
    conn.execute("""INSERT INTO discussion_links (owner_id,session_id,request_key,essay_id,paragraph,note_index,chunk_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                 (owner, session_id, request_key, row["id"], paragraph, note_index, chunk["id"]))
    return interviews.view(conn, owner, interviews.session_row(conn, owner, session_id))


def start(db, owner, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        return start_locked(conn, owner, fields.essay_id, fields.paragraph, fields.note_index,
                            fields.request_key, fields.use_portrait)


def change_status(db, owner, session_id, status):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = interviews.session_row(conn, owner, session_id)
        if not row["is_discussion"]:
            raise Problem("not_found")
        if status == "active" and row["status"] not in ("completed", "active"):
            raise Problem("conflict")
        return interviews.set_status_locked(conn, owner, session_id, row, status)


def reflection_row(conn, owner, reflection_id):
    row = conn.execute("""SELECT r.id,r.essay_id,r.essay_version,r.session_id,r.paragraph,r.note_index,r.chunk_id,
                          r.kind,r.content,r.status,r.version,r.created_at,r.updated_at,e.book_id,e.run_id
                          FROM reading_reflections r JOIN reading_essays e
                          ON (e.owner_id,e.id)=(r.owner_id,r.essay_id) WHERE r.owner_id=%s AND r.id=%s""",
                       (owner, reflection_id)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def save(db, owner, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        old = conn.execute("SELECT * FROM reading_reflections WHERE owner_id=%s AND request_key=%s",
                           (owner, fields.request_key)).fetchone()
        if old:
            if (old["essay_id"], old["paragraph"], old["note_index"], old["kind"], old["content"], old["session_id"]) != (
                    fields.essay_id, fields.paragraph, fields.note_index, fields.kind, fields.content, fields.session_id):
                raise Problem("request_key_conflict")
            return reflection_row(conn, owner, old["id"])
        _, _, chunk = selection(conn, owner, fields.essay_id, fields.paragraph, fields.note_index)
        if fields.session_id:
            link = conn.execute("""SELECT 1 FROM discussion_links WHERE owner_id=%s AND session_id=%s
                                    AND essay_id=%s AND paragraph=%s AND note_index IS NOT DISTINCT FROM %s""",
                                (owner, fields.session_id, fields.essay_id, fields.paragraph, fields.note_index)).fetchone()
            if not link:
                raise Problem("not_found")
        row = conn.execute("""INSERT INTO reading_reflections
            (owner_id,request_key,essay_id,session_id,paragraph,note_index,chunk_id,kind,content)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (owner, fields.request_key, fields.essay_id, fields.session_id, fields.paragraph, fields.note_index,
             chunk["id"], fields.kind, fields.content)).fetchone()
        return reflection_row(conn, owner, row["id"])


def listing(db, owner, query="", status=None):
    with db.connect() as conn:
        rows = conn.execute("""SELECT r.id,r.essay_id,r.essay_version,r.session_id,r.paragraph,r.note_index,r.chunk_id,
            r.kind,r.content,r.status,r.version,r.created_at,r.updated_at,e.book_id,e.run_id,b.title AS book_title
            FROM reading_reflections r
            JOIN reading_essays e ON (e.owner_id,e.id)=(r.owner_id,r.essay_id)
            JOIN books b ON (b.owner_id,b.id)=(e.owner_id,e.book_id)
            WHERE r.owner_id=%s AND (%s::text IS NULL OR r.status=%s)
            ORDER BY r.updated_at DESC,r.id""", (owner, status, status)).fetchall()
        return [r for r in rows if query.casefold() in (r["content"] + " " + r["book_title"]).casefold()]


def update(db, owner, reflection_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = reflection_row(conn, owner, reflection_id)
        if row["version"] != fields.version:
            raise Problem("conflict")
        conn.execute("""UPDATE reading_reflections SET content=%s,status=%s,version=version+1,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (fields.content, fields.status, owner, reflection_id))
        return reflection_row(conn, owner, reflection_id)


def remove(db, owner, reflection_id):
    with db.connect() as conn:
        lock_owner(conn, owner)
        reflection_row(conn, owner, reflection_id)
        conn.execute("DELETE FROM reading_reflections WHERE owner_id=%s AND id=%s", (owner, reflection_id))


def reopen(db, owner, reflection_id, request_key, use_portrait):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = reflection_row(conn, owner, reflection_id)
        if row["session_id"]:
            session = interviews.session_row(conn, owner, row["session_id"])
            return interviews.set_status_locked(conn, owner, row["session_id"], session, "active")
        view = start_locked(conn, owner, row["essay_id"], row["paragraph"], row["note_index"], request_key, use_portrait)
        conn.execute("""UPDATE reading_reflections SET session_id=%s,version=version+1,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (view["session"]["id"], owner, reflection_id))
        return view


def erase_for_essays(conn, owner, essay_ids):
    from .interview_erase import delete_session_locked
    if not essay_ids:
        return
    links = conn.execute("SELECT session_id FROM discussion_links WHERE owner_id=%s AND essay_id=ANY(%s::uuid[])",
                         (owner, list(essay_ids))).fetchall()
    for link in links:
        session_id = link["session_id"]
        deleted = conn.execute("DELETE FROM discussion_links WHERE owner_id=%s AND session_id=%s", (owner, session_id))
        if deleted.rowcount:
            delete_session_locked(conn, owner, session_id)


def erase_for_book(conn, owner, book):
    rows = conn.execute("SELECT id FROM reading_essays WHERE owner_id=%s AND book_id=%s", (owner, book)).fetchall()
    erase_for_essays(conn, owner, [r["id"] for r in rows])
