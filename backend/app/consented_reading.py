"""Local-only consent binding for the synthetic reading fixture."""
import hashlib
import json
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints
from typing import Annotated

from . import books, jobs, reading, reading_privacy as privacy, work_analysis as work
from .book_contracts import BookMetadata
from .contracts import RequestBody
from .db import consume_request, lock_owner
from .errors import Problem
from .consented_reading_model import FixtureReading
from .reading_verify import SourceVerifier, word_count
from .work_contracts import StartWork


class Launch(RequestBody):
    digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    request_key: UUID


def fixture_bytes(source):
    return ("Вымышленный учебный набор " + str(source) + "\n\n" + "\n\n".join(
        privacy.BOOK["fragments"])).encode("utf-8")


def fixture_state(db, owner, source):
    if db.settings.work_provider != "fixture":
        raise Problem("privacy_blocked")
    # Serialize provisioning without holding the owner lock across book upload.
    with db.connect() as guard:
        guard.execute("SELECT pg_advisory_xact_lock(11011205, hashtext(%s))", (str(owner),))
        row = guard.execute("""SELECT * FROM reading_privacy_sources
            WHERE owner_id=%s AND id=%s AND kind='book'""", (owner, source)).fetchone()
        if not row or not privacy.eligible(row) or row["content"] != privacy.BOOK:
            raise Problem("privacy_selection")
        link = guard.execute("SELECT book_id FROM reading_consent_books WHERE owner_id=%s AND source_id=%s",
                             (owner, source)).fetchone()
        if not link:
            uploaded = books.upload(db, owner, "synthetic-consent.txt", fixture_bytes(source),
                BookMetadata(title=privacy.BOOK["title"], author="Вымышленный автор"))
            if uploaded["duplicate"]:
                raise Problem("conflict")
            book = uploaded["book"]["id"]
            try:
                guard.execute("INSERT INTO reading_consent_books VALUES (%s,%s,%s)", (owner, source, book))
            except Exception:
                books.remove(db, owner, book)
                raise
        else:
            book = link["book_id"]
        row = books.book_row(guard, owner, book)
        if row["sha256"] != hashlib.sha256(fixture_bytes(source)).hexdigest():
            raise Problem("privacy_stale")
        if row["status"] != "ready":
            return {"book_id": str(book), "status": row["status"]}
        run = work.start(db, owner, book, StartWork())
        return {"book_id": str(book), "run_id": str(run["id"]), "status": run["status"]}


def remove_source(db, owner, source):
    with db.connect() as guard:
        guard.execute("SELECT pg_advisory_xact_lock(11011205, hashtext(%s))", (str(owner),))
        link = guard.execute("SELECT book_id FROM reading_consent_books WHERE owner_id=%s AND source_id=%s",
                             (owner, source)).fetchone()
        if link:
            books.remove(db, owner, link["book_id"])
    with db.connect() as conn:
        return privacy.change_source(conn, owner, source, delete=True)


def bound_material(conn, owner, view):
    selection, data = view["selection"], view["data"]
    source = UUID(selection["book"]["id"])
    link = conn.execute("SELECT book_id FROM reading_consent_books WHERE owner_id=%s AND source_id=%s",
                        (owner, source)).fetchone()
    if not link:
        raise Problem("privacy_blocked")
    book = books.book_row(conn, owner, link["book_id"], locked=True)
    if book["status"] != "ready" or book["sha256"] != hashlib.sha256(fixture_bytes(source)).hexdigest():
        raise Problem("privacy_stale")
    runs = conn.execute("""SELECT * FROM work_runs WHERE owner_id=%s AND book_id=%s AND status='ready'
        ORDER BY version DESC""", (owner, book["id"])).fetchall()
    run = next((r for r in runs if r["settings"]["provider"] == "fixture"
                and r["text_hash"] == work.text_hash(work.sections(conn, owner, book["id"]))), None)
    if not run:
        raise Problem("privacy_blocked")
    chunks = work.chunk_rows(conn, run)
    selected, mapping = {}, []
    for fragment in data["fragments"]:
        text = fragment["text"]
        chunk = next((c for c in chunks if text in c["content"]), None)
        if not chunk:
            raise Problem("privacy_stale")
        key = str(chunk["id"])
        mapping.append({"index": fragment["index"], "paragraph_index": len(mapping), "chunk_id": key,
                        "section_id": str(chunk["section_id"]),
                        "offset": chunk["start_char"] + chunk["content"].index(text)})
        if key not in selected:
            selected[key] = {"id": key, "section_id": str(chunk["section_id"]),
                             "start_char": chunk["start_char"], "end_char": chunk["end_char"], "content": ""}
        selected[key]["content"] += ("\n" if selected[key]["content"] else "") + text
    context = [{"id": c["id"], "version": c["version"], "origin": c["origin"], "kind": "belief",
                "confirmation": "confirmed" if c["origin"] == "direct_statement" else "unconfirmed",
                "content": c["text"]} for c in data["context"]]
    material = {"settings": {"goal": data["goal"], "mode": data["mode"], "pages": data["pages"],
                             "language": "ru", "generator": reading.GENERATOR,
                             "run_version": run["version"], "text_hash": run["text_hash"],
                             "analysis_config_hash": run["config_hash"], "fixture_book_version": book["version"]},
                "context": context, "source_words": sum(word_count(f["text"]) for f in data["fragments"]),
                "genre": "fiction", "work_model": {}, "chunks": list(selected.values())}
    return book["id"], run["id"], material, mapping


def launch(db, owner, preview_id, fields):
    digest = hashlib.sha256(json.dumps({"preview": str(preview_id), "digest": fields.digest},
                                      sort_keys=True).encode()).hexdigest()
    with db.connect() as conn:
        lock_owner(conn, owner)
        previous = conn.execute("SELECT * FROM reading_consent_runs WHERE owner_id=%s AND request_key=%s",
                                (owner, fields.request_key)).fetchone()
        if previous:
            if previous["request_hash"] != digest or previous["preview_id"] != preview_id:
                raise Problem("request_key_conflict")
            return result(conn, owner, previous["essay_id"])
        row = privacy.preview_row(conn, owner, preview_id, locked=True)
        if row["state"] != "confirmed" or row["digest"] != fields.digest:
            raise privacy.stale("Согласие отсутствует, отозвано или отпечаток изменился.")
        if conn.execute("SELECT 1 FROM reading_consent_runs WHERE owner_id=%s AND preview_id=%s",
                        (owner, preview_id)).fetchone():
            raise Problem("request_key_conflict")
        view = privacy.current_view(conn, owner, row)
        if view["blockers"]:
            raise Problem("privacy_blocked")
        book, run, material, mapping = bound_material(conn, owner, view)
        if conn.execute("SELECT 1 FROM reading_essays WHERE owner_id=%s AND request_key=%s",
                        (owner, fields.request_key)).fetchone():
            raise Problem("request_key_conflict")
        jobs.job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        essay = uuid4()
        job = conn.execute("""INSERT INTO jobs (owner_id,request_key,type,params,max_attempts)
            VALUES (%s,%s,'essay',%s,%s) RETURNING id""",
            (owner, uuid4(), Jsonb({"essay_id": str(essay), "book_id": str(book)}),
             db.settings.jobs_max_attempts)).fetchone()["id"]
        conn.execute("""INSERT INTO reading_essays
            (id,owner_id,book_id,run_id,job_id,request_key,request_hash,settings,status,phase)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued','context')""",
            (essay, owner, book, run, job, fields.request_key, digest, Jsonb(material["settings"])))
        snapshot = {"material": material, "fragment_map": mapping, "messages": view["messages"],
                    "selection": view["selection"], "policy_version": view["policy_version"],
                    "price_version": view["price_version"]}
        conn.execute("""INSERT INTO reading_consent_runs
            (owner_id,preview_id,essay_id,request_key,request_hash,digest,snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (owner, preview_id, essay, fields.request_key, digest, fields.digest, Jsonb(snapshot)))
        return result(conn, owner, essay)


def result(conn, owner, essay):
    row = conn.execute("""SELECT e.id,e.book_id,e.run_id,e.status,e.phase,e.error_code,e.result,
        c.preview_id,c.digest,c.snapshot FROM reading_essays e JOIN reading_consent_runs c
        ON (e.owner_id,e.id)=(c.owner_id,c.essay_id) WHERE e.owner_id=%s AND e.id=%s""",
        (owner, essay)).fetchone()
    if not row:
        raise Problem("not_found")
    return {k: v for k, v in row.items() if k != "snapshot"} | {
        "context": row["snapshot"]["material"]["context"], "fragment_map": row["snapshot"]["fragment_map"],
        "external_enabled": False}


def linked(conn, owner, essay):
    return conn.execute("SELECT * FROM reading_consent_runs WHERE owner_id=%s AND essay_id=%s",
                        (owner, essay)).fetchone()


def applicable(conn, owner, link):
    lock_owner(conn, owner)
    row = privacy.preview_row(conn, owner, link["preview_id"], locked=True)
    if row["state"] != "confirmed" or row["digest"] != link["digest"]:
        raise Problem("privacy_stale")
    view = privacy.current_view(conn, owner, row)
    _, run, material, mapping = bound_material(conn, owner, view)
    if (view["blockers"] or material != link["snapshot"]["material"]
            or mapping != link["snapshot"]["fragment_map"]):
        raise Problem("privacy_stale")


def process(db, claim):
    owner = claim["owner_id"]
    essay = UUID(claim["params"]["essay_id"])
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = reading.fence(conn, claim)
        link = linked(conn, owner, essay)
        if not row or not link:
            return
        applicable(conn, owner, link)
        material = link["snapshot"]["material"]
        conn.execute("""UPDATE reading_essays SET status='running',phase='generate',updated_at=clock_timestamp()
            WHERE owner_id=%s AND id=%s""", (owner, essay))
    # A reclaimed worker may recompute this deterministic local result. No provider is called.
    draft = FixtureReading().generate(material, 0)
    metrics = SourceVerifier().verify(draft, material)
    for note in draft.notes:
        if note.chunk_id and note.chunk_id not in draft.paragraphs[note.paragraph].sources:
            raise Problem("reading_invalid")
    with db.connect() as conn:
        lock_owner(conn, owner)
        if not reading.fence(conn, claim):
            return
        link = linked(conn, owner, essay)
        if not link:
            return
        applicable(conn, owner, link)
        lease = conn.execute(f"""UPDATE jobs SET status='succeeded',progress=3,lease_id=NULL,lease_expires_at=NULL,
            updated_at=clock_timestamp() WHERE {jobs.CURRENT_LEASE} RETURNING id""",
            jobs.lease_params(claim)).fetchone()
        if not lease:
            return
        conn.execute("""UPDATE reading_essays SET status='ready',phase='complete',result=%s,draft=NULL,
            error_code=NULL,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
            (Jsonb(draft.model_dump(mode="json") | metrics), owner, essay))
