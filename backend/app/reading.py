import hashlib
import json
import re
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from . import books, jobs, portrait, portrait_retrospective as retrospective, work_analysis as work
from .db import consume_request, lock_owner
from .errors import Problem
from .reading_model import generator
from .reading_verify import SourceVerifier, word_count

MAX_CONTEXT = 6
GENERATOR = "fixture-reading-v1"


def json_data(value):
    return json.loads(json.dumps(value, default=portrait.json_value, ensure_ascii=False))


def words(text):
    return {word[:5] for word in re.findall(r"[^\W\d_]+", text.casefold()) if len(word) >= 4}


def candidates(conn, owner, run, goal):
    return rank_candidates(portrait.list_items(conn, owner, view="active"), run, goal)


def rank_candidates(rows, run, goal, historical=False):
    genre = run["settings"]["genre"]
    themes = " ".join((run["result"] or {}).get("themes", []))
    genre_terms = ("знание задача применение практика обучение метод" if genre == "education" else
                   "ценности выбор убеждения решение интерпретация конфликт смысл")
    query = words(goal + " " + themes + " " + genre_terms)
    kinds = ("belief", "reasoning", "life_context", "open_question") if genre != "education" else (
        "reasoning", "life_context", "open_question")
    ranked = []
    for row in rows:
        if row["kind"] not in kinds or row["confirmation"] == "rejected":
            continue
        overlap = len(query & words(row["content"] + " " + (row["conditions"] or "")))
        if not overlap:
            continue
        ranked.append((overlap * 2 + int(row["kind"] in kinds[:2]), row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    fields = ("id", "version", "kind", "origin", "confirmation", "content", "actuality")
    if historical:
        fields += ("sources", "conditions", "arguments", "valid_from", "valid_until")
    return [{key: row[key] for key in fields} for _, row in ranked[:MAX_CONTEXT]]


def historical_candidates(conn, owner, run, goal, at):
    cut = retrospective.state(conn, owner, at)
    day = at.date()
    rows = []
    for entry in cut['items']:
        value = entry['value']
        if (value['actuality'] != 'current' or value['confirmation'] == 'rejected'
            or value.get('valid_from') and value['valid_from'] > day.isoformat()
            or value.get('valid_until') and value['valid_until'] < day.isoformat()):
            continue
        if value['origin'] != 'direct_statement' and not any(
            s['kind'] == 'manual' or s.get('message_id') for s in value['sources']):
            continue
        rows.append({**value, 'id': entry['id'], 'version': entry['version']})
    token = hashlib.sha256(json.dumps(json_data(cut), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return rank_candidates(rows, run, goal, historical=True), cut['complete'], token


def ready_run(conn, owner, book, run_id, locked=False):
    row = books.book_row(conn, owner, book, locked=locked)
    if row["status"] != "ready":
        raise Problem("book_not_ready")
    run = work.run_row(conn, owner, book, run_id)
    if run["status"] != "ready":
        raise Problem("work_not_ready")
    return run


def preview(db, owner, book, run_id, goal, context_mode='current', history_at=None):
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        run = ready_run(conn, owner, book, run_id)
        history = {}
        if context_mode == 'historical':
            items, complete, token = historical_candidates(conn, owner, run, goal, history_at)
            history = {'history_at': history_at, 'history_complete': complete, 'history_token': token,
                       'run_version': run['version']}
        else:
            items = candidates(conn, owner, run, goal)
        suggested = "moderate" if items else "neutral"
        genre = run["settings"]["genre"]
        focus = "задач и применимости" if genre == "education" else "тем и возможных интерпретаций"
        reason = (f"Умеренный режим позволяет осторожно связать текст с выбранным контекстом при разборе {focus}."
                  if items else "Подходящего актуального контекста нет. Рекомендуется нейтральное чтение.")
        if context_mode == 'historical' and not items:
            reason = 'В выбранном срезе нет подходящих элементов. Можно выбрать другой момент или нейтральное чтение.'
        return {"suggested_mode": suggested, "reason": reason, "items": items, **history}


def contexts(conn, owner, essay):
    return [r["snapshot"] for r in conn.execute(
        "SELECT snapshot FROM reading_context WHERE owner_id=%s AND essay_id=%s ORDER BY item_id", (owner, essay))]


def public(conn, row):
    from . import consented_reading as consent
    link = consent.linked(conn, row["owner_id"], row["id"])
    context = link["snapshot"]["material"]["context"] if link else contexts(conn, row["owner_id"], row["id"])
    return {key: value for key, value in row.items() if key not in ("owner_id", "draft", "request_hash", "request_key", "job_id")} | {
        "context": context, "consent_preview_id": link["preview_id"] if link else None}


def row_for(conn, owner, book, essay, locked=False):
    row = conn.execute("SELECT * FROM reading_essays WHERE owner_id=%s AND book_id=%s AND id=%s" +
                       (" FOR UPDATE" if locked else ""), (owner, book, essay)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def create(db, owner, book, fields):
    excluded = {"request_key"}
    if fields.context_mode == "current":
        # Preserve request hashes issued before historical reading was introduced.
        excluded |= {"context_mode", "history_at", "history_token", "source_essay_id"}
    payload = fields.model_dump(mode="json", exclude=excluded)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with db.connect() as conn:
        lock_owner(conn, owner)
        replay = conn.execute("SELECT * FROM reading_essays WHERE owner_id=%s AND request_key=%s",
                              (owner, fields.request_key)).fetchone()
        if replay:
            if replay["request_hash"] != digest or replay["book_id"] != book:
                raise Problem("request_key_conflict")
            return public(conn, replay)
        run = ready_run(conn, owner, book, fields.run_id, locked=True)
        if fields.mode == "neutral" and fields.context:
            raise Problem("reading_context")
        complete = None
        if fields.context_mode == 'historical':
            items, complete, token = historical_candidates(conn, owner, run, fields.goal, fields.history_at)
            if token != fields.history_token:
                raise Problem('reading_context')
            if fields.source_essay_id:
                if row_for(conn, owner, book, fields.source_essay_id)['status'] != 'ready':
                    raise Problem('conflict')
            if fields.mode != 'neutral' and not fields.context:
                raise Problem('reading_context')
        else:
            items = candidates(conn, owner, run, fields.goal)
        allowed = {str(item["id"]): item for item in items}
        selected = []
        seen = set()
        for choice in fields.context:
            key = str(choice.id)
            item = allowed.get(key)
            if not item or item["version"] != choice.version or key in seen:
                raise Problem("reading_context")
            selected.append(json_data(item))
            seen.add(key)
        jobs.job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        essay, job_key = uuid4(), uuid4()
        job = conn.execute("""INSERT INTO jobs (owner_id,request_key,type,params,max_attempts)
                              VALUES (%s,%s,'essay',%s,%s) RETURNING id""",
                           (owner, job_key, Jsonb({"essay_id": str(essay), "book_id": str(book)}),
                            db.settings.jobs_max_attempts)).fetchone()["id"]
        settings = {"goal": fields.goal or "Общее понимание", "mode": fields.mode, "pages": fields.pages,
                    "language": "ru", "generator": GENERATOR, "run_version": run["version"],
                    "text_hash": run["text_hash"], "analysis_config_hash": run["config_hash"]}
        conn.execute("""INSERT INTO reading_essays
                        (id,owner_id,book_id,run_id,job_id,request_key,request_hash,settings,status,phase,
                         historical_at,history_complete,source_essay_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued','context',%s,%s,%s)""",
                     (essay, owner, book, fields.run_id, job, fields.request_key, digest, Jsonb(settings),
                      fields.history_at, complete, fields.source_essay_id))
        for item in selected:
            conn.execute("INSERT INTO reading_context VALUES (%s,%s,%s,%s,%s)",
                         (owner, essay, item["id"], item["version"], Jsonb(item)))
        return public(conn, row_for(conn, owner, book, essay))


def listing(db, owner, book):
    with db.connect() as conn:
        books.book_row(conn, owner, book)
        rows = conn.execute("SELECT * FROM reading_essays WHERE owner_id=%s AND book_id=%s ORDER BY created_at DESC,id",
                            (owner, book)).fetchall()
        return [{key: value for key, value in public(conn, row).items() if key != "result"} for row in rows]


def detail(db, owner, book, essay):
    with db.connect() as conn:
        return public(conn, row_for(conn, owner, book, essay))


def remove(db, owner, book, essay):
    with db.connect() as conn:
        from .discussion import erase_for_essays
        lock_owner(conn, owner)
        row_for(conn, owner, book, essay, locked=True)
        erase_for_essays(conn, owner, [essay])
        if conn.execute("DELETE FROM full_reading_plans WHERE owner_id=%s AND essay_id=%s RETURNING id",
                        (owner, essay)).fetchone():
            return
        conn.execute("DELETE FROM reading_essays WHERE owner_id=%s AND book_id=%s AND id=%s", (owner, book, essay))


def erase_dialog_readings(conn, owner, dialog):
    from .discussion import erase_for_essays
    reference = Jsonb([{"dialog_id": str(dialog)}])
    rows = conn.execute("""SELECT DISTINCT e.id FROM reading_essays e JOIN reading_context c
                    ON (e.owner_id,e.id)=(c.owner_id,c.essay_id)
                    WHERE c.owner_id=%s AND (
                        EXISTS (SELECT 1 FROM portrait_item_sources s JOIN portrait_sources p
                                ON (p.owner_id,p.id)=(s.owner_id,s.source_id)
                                WHERE s.owner_id=c.owner_id AND s.item_id=c.item_id AND p.dialog_id=%s)
                        OR c.snapshot->'sources' @> %s
                        OR EXISTS (SELECT 1 FROM portrait_history h
                                   WHERE (h.owner_id,h.item_id)=(c.owner_id,c.item_id)
                                   AND (h.current->'sources' @> %s OR h.previous->'sources' @> %s)))""",
                 (owner, dialog, reference, reference, reference)).fetchall()
    ids = [row["id"] for row in rows]
    erase_for_essays(conn, owner, ids)
    if ids:
        conn.execute("DELETE FROM reading_essays WHERE owner_id=%s AND id=ANY(%s::uuid[])", (owner, ids))


def retry(db, owner, book, essay):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = row_for(conn, owner, book, essay, locked=True)
        if conn.execute("SELECT 1 FROM full_reading_plans WHERE owner_id=%s AND essay_id=%s",
                        (owner, essay)).fetchone():
            raise Problem("ai_retry")
        job = conn.execute("SELECT * FROM jobs WHERE owner_id=%s AND id=%s FOR UPDATE",
                           (owner, row["job_id"])).fetchone()
        if row["status"] != "failed" or row["generation_attempts"] >= 2 or not job or job["attempts"] >= job["max_attempts"]:
            raise Problem("conflict")
        jobs.job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        conn.execute("UPDATE jobs SET status='queued',error_code=NULL,updated_at=clock_timestamp() WHERE id=%s",
                     (row["job_id"],))
        conn.execute("""UPDATE reading_essays SET status='queued',error_code=NULL,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (owner, essay))
        return public(conn, row_for(conn, owner, book, essay))


def fence(conn, claim):
    owner = claim["owner_id"]
    book, essay = UUID(claim["params"]["book_id"]), UUID(claim["params"]["essay_id"])
    if not conn.execute("SELECT id FROM books WHERE owner_id=%s AND id=%s AND status='ready' FOR UPDATE",
                        (owner, book)).fetchone():
        return None
    row = conn.execute("SELECT * FROM reading_essays WHERE owner_id=%s AND book_id=%s AND id=%s FOR UPDATE",
                       (owner, book, essay)).fetchone()
    lease = conn.execute(f"SELECT id FROM jobs WHERE {jobs.CURRENT_LEASE} FOR UPDATE", jobs.lease_params(claim)).fetchone()
    return row if row and lease and row["job_id"] == claim["id"] else None


def material(conn, row):
    run = work.run_row(conn, row["owner_id"], row["book_id"], row["run_id"])
    chunks = work.chunk_rows(conn, run)
    if str(run["settings"].get("algorithm", "")).startswith("full-reading-"):
        source_words = sum(word_count(c["content"]) for c in chunks)
    else:
        source_words = sum(word_count(s["content"]) for s in work.sections(conn, row["owner_id"], row["book_id"]))
    return json_data({"settings": row["settings"], "context": contexts(conn, row["owner_id"], row["id"]),
                      "source_words": source_words,
                      "genre": run["settings"]["genre"], "work_model": run["result"], "chunks": [
                          {key: chunk[key] for key in ("id", "section_id", "content", "start_char", "end_char")}
                          for chunk in chunks]})


def fail(db, claim, code):
    with db.connect() as conn:
        row = fence(conn, claim)
        if not row:
            return
        conn.execute("""UPDATE reading_essays SET status='failed',error_code=%s,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (code, row["owner_id"], row["id"]))
        conn.execute("""UPDATE jobs SET status='failed',error_code=%s,lease_id=NULL,lease_expires_at=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (code, row["owner_id"], claim["id"]))


def process(db, claim):
    from . import consented_reading as consent
    with db.connect() as conn:
        full = conn.execute("SELECT 1 FROM full_reading_plans WHERE owner_id=%s AND essay_id=%s",
                            (claim["owner_id"], UUID(claim["params"]["essay_id"]))).fetchone()
        link = consent.linked(conn, claim["owner_id"], UUID(claim["params"]["essay_id"]))
    if full:
        from . import full_reading
        return full_reading.process(db, claim)
    if link:
        return consent.process(db, claim)
    from .reading_contracts import EssayDraft
    while True:
        with db.connect() as conn:
            row = fence(conn, claim)
            if not row:
                return
            data = material(conn, row)
            if row["draft"] is None:
                if row["generation_attempts"] >= 2:
                    raise Problem("reading_invalid")
                revision = row["generation_attempts"]
                conn.execute("""UPDATE reading_essays SET status='running',phase='generate',
                                generation_attempts=generation_attempts+1,updated_at=clock_timestamp() WHERE id=%s""",
                             (row["id"],))
            else:
                revision = None
        if revision is not None:
            draft = generator(db.settings).generate(data, revision)
            with db.connect() as conn:
                if not fence(conn, claim):
                    return
                conn.execute("""UPDATE reading_essays SET draft=%s,phase='verify',updated_at=clock_timestamp()
                                WHERE owner_id=%s AND id=%s""",
                             (Jsonb(draft.model_dump(mode="json")), row["owner_id"], row["id"]))
            continue
        draft = EssayDraft.model_validate(row["draft"])
        try:
            metrics = SourceVerifier().verify(draft, data)
            break
        except Problem as error:
            if row["generation_attempts"] >= 2 or error.code not in ("reading_length", "reading_invalid"):
                raise
            with db.connect() as conn:
                if not fence(conn, claim):
                    return
                conn.execute("UPDATE reading_essays SET draft=NULL WHERE owner_id=%s AND id=%s",
                             (row["owner_id"], row["id"]))
    with db.connect() as conn:
        current = fence(conn, claim)
        if not current:
            return
        conn.execute("""UPDATE reading_essays SET status='ready',phase='complete',result=%s,draft=NULL,
                        error_code=NULL,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                     (Jsonb(draft.model_dump(mode="json") | metrics), row["owner_id"], row["id"]))
        conn.execute("""UPDATE jobs SET status='succeeded',progress=3,lease_id=NULL,lease_expires_at=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (row["owner_id"], claim["id"]))


def export_markdown(db, owner, book, essay):
    with db.connect() as conn:
        row = row_for(conn, owner, book, essay)
        if row["status"] != "ready":
            raise Problem("conflict")
        result = row["result"]
        chunks = {str(c["id"]): c for c in work.chunk_rows(conn, work.run_row(conn, owner, book, row["run_id"]))}
        lines = ["# Чтение произведения", "", f"Цель: {row['settings']['goal']}",
                 f"Режим: {row['settings']['mode']}; объём: {result['words']} слов.", ""]
        if row['historical_at']:
            lines.extend([f"Повторное чтение · портрет {row['historical_at'].isoformat()} · "
                          f"анализ v{row['settings']['run_version']}.", ""])
        for paragraph in result["paragraphs"]:
            lines.extend([paragraph["text"], ""])
        lines.extend(["## Ремарки", ""])
        for note in result["notes"]:
            lines.append(f"- Абзац {note['paragraph'] + 1} · {note['kind']} · {note['provenance']}. {note['text']}")
            if note["quote"]:
                lines.append(f"  > {note['quote']}")
            if note["translation"]:
                lines.append(f"  Перевод: {note['translation']}")
            if note["chunk_id"]:
                chunk = chunks[note["chunk_id"]]
                url = f"{db.settings.app_origin}/api/books/{book}/sections/{chunk['section_id']}?offset={chunk['start_char']}"
                lines.append(f"  [Источник]({url})")
            if note["context_id"]:
                lines.append(f"  Портрет: {note['context_id']}, версия {note['context_version']}.")
        lines.extend(["", "## Ограничения", *["- " + item for item in result["limitations"]]])
        return "\n".join(lines) + "\n"
