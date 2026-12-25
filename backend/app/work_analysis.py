import hashlib
import json
import math
import re
from uuid import UUID, uuid4, uuid5

from psycopg.types.json import Jsonb

from . import books, jobs
from .db import consume_request, lock_owner
from .errors import Problem
from .work_adapters import adapters

MAX_CHUNKS = 100
ALGORITHM = "paragraph-v1"
PROMPT = "work-v1"


def split_text(text, size, overlap):
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            floor = start + size // 2
            boundary = text.rfind("\n\n", floor, end)
            if boundary < floor:
                boundary = text.rfind("\n", floor, end)
            if boundary < floor:
                boundary = text.rfind(" ", floor, end)
            if boundary >= floor:
                end = boundary + 1
        if text[start:end].strip():
            yield start, end, text[start:end]
        if end == len(text):
            break
        start = max(start + 1, end - overlap)


def sections(conn, owner, book):
    return conn.execute("""SELECT id,position,heading,page_number,content FROM book_sections
                           WHERE owner_id=%s AND book_id=%s ORDER BY position""", (owner, book)).fetchall()


def text_hash(rows):
    digest = hashlib.sha256()
    for row in rows:
        content = row["content"].encode()
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def configuration(settings, fields):
    return dict(genre=fields.genre, chunk_size=fields.chunk_size, overlap=fields.chunk_size // 8,
                algorithm=ALGORITHM, prompt=PROMPT, language="ru", provider=settings.work_provider,
                analysis_model=settings.work_analysis_model if settings.work_provider == "openai" else "fixture-analysis-v1",
                embedding_model=settings.work_embedding_model if settings.work_provider == "openai" else "fixture-concepts-v1",
                dimensions=settings.work_embedding_dimensions, max_requests=settings.work_max_requests)


def run_row(conn, owner, book, run, locked=False):
    row = conn.execute("""SELECT * FROM work_runs WHERE owner_id=%s AND book_id=%s AND id=%s""" +
                       (" FOR UPDATE" if locked else ""), (owner, book, run)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def summary(conn, row):
    counts = conn.execute("""SELECT count(*) AS total,count(embedding) AS indexed,count(analysis) AS analyzed
                             FROM work_chunks WHERE owner_id=%s AND run_id=%s""",
                          (row["owner_id"], row["id"])).fetchone()
    return {key: value for key, value in row.items() if key != "owner_id"} | counts


def enqueue(conn, db, owner, book, run):
    jobs.job_capacity(conn, db, owner)
    consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
    job = conn.execute("""INSERT INTO jobs (owner_id,request_key,type,params,max_attempts)
                           VALUES (%s,%s,'work',%s,%s) RETURNING id""",
                       (owner, uuid4(), Jsonb({"book_id": str(book), "run_id": str(run)}),
                        db.settings.jobs_max_attempts)).fetchone()
    conn.execute("INSERT INTO book_jobs VALUES (%s,%s,%s)", (owner, book, job["id"]))


def start(db, owner, book, fields):
    adapters(db.settings)
    config = configuration(db.settings, fields)
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = books.book_row(conn, owner, book, locked=True)
        if row["status"] != "ready":
            raise Problem("book_not_ready")
        digest = text_hash(sections(conn, owner, book))
        active = conn.execute("""SELECT 1 FROM work_runs WHERE owner_id=%s AND book_id=%s
                                 AND status IN ('queued','running')""", (owner, book)).fetchone()
        old = conn.execute("""SELECT * FROM work_runs WHERE owner_id=%s AND book_id=%s AND text_hash=%s
                              AND config_hash=%s ORDER BY version DESC LIMIT 1""", (owner, book, digest, fingerprint)).fetchone()
        if old and old["status"] in ("ready", "queued", "running"):
            return summary(conn, old)
        if active:
            raise Problem("conflict")
        if old:
            if old["requests"] >= config["max_requests"]:
                raise Problem("work_limit")
            run = old["id"]
            conn.execute("""UPDATE work_runs SET status='queued',error_code=NULL,updated_at=clock_timestamp()
                            WHERE owner_id=%s AND id=%s""", (owner, run))
        else:
            version = conn.execute("SELECT COALESCE(max(version),0)+1 AS n FROM work_runs WHERE owner_id=%s AND book_id=%s",
                                   (owner, book)).fetchone()["n"]
            run = uuid4()
            conn.execute("""INSERT INTO work_runs (id,owner_id,book_id,version,text_hash,config_hash,settings,status,phase)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,'queued','split')""",
                         (run, owner, book, version, digest, fingerprint, Jsonb(config)))
        enqueue(conn, db, owner, book, run)
        return summary(conn, run_row(conn, owner, book, run))


def list_runs(db, owner, book):
    with db.connect() as conn:
        books.book_row(conn, owner, book)
        rows = conn.execute("SELECT * FROM work_runs WHERE owner_id=%s AND book_id=%s ORDER BY version DESC",
                            (owner, book)).fetchall()
        return [summary(conn, row) for row in rows]


def fence(conn, claim):
    owner = claim["owner_id"]
    book = UUID(claim["params"]["book_id"])
    run = UUID(claim["params"]["run_id"])
    current = conn.execute("SELECT id FROM books WHERE owner_id=%s AND id=%s FOR UPDATE", (owner, book)).fetchone()
    if not current:
        return None
    lease = conn.execute(f"SELECT id FROM jobs WHERE {jobs.CURRENT_LEASE} FOR UPDATE", jobs.lease_params(claim)).fetchone()
    if not lease:
        return None
    return run_row(conn, owner, book, run, locked=True)


def chunk_rows(conn, row):
    return conn.execute("""SELECT id,section_id,position,start_char,end_char,content,embedding,analysis
                           FROM work_chunks WHERE owner_id=%s AND run_id=%s ORDER BY position""",
                        (row["owner_id"], row["id"])).fetchall()


def validate_vector(vector, dimensions):
    if len(vector) != dimensions or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vector):
        raise Problem("work_vector")
    if not any(vector):
        raise Problem("work_vector")
    return vector


def verify_claims(claims, chunks):
    sources = {str(chunk["id"]): chunk["content"] for chunk in chunks}
    for claim in claims:
        source = sources.get(str(claim.chunk_id))
        if source is None or (claim.quote and claim.quote not in source):
            raise Problem("work_invalid")


def vector_column(conn):
    return conn.execute("""SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='work_chunks'::regclass
                          AND attname='embedding_vector' AND NOT attisdropped) AS present""").fetchone()["present"]


def reserve_call(db, claim):
    with db.connect() as conn:
        row = fence(conn, claim)
        if not row:
            return False
        if row["requests"] >= row["settings"]["max_requests"]:
            raise Problem("work_limit")
        conn.execute("UPDATE work_runs SET requests=requests+1 WHERE owner_id=%s AND id=%s",
                     (row["owner_id"], row["id"]))
        return True


def fail(db, claim, code):
    with db.connect() as conn:
        row = fence(conn, claim)
        if not row:
            return
        conn.execute("""UPDATE work_runs SET status='failed',error_code=%s,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (code, row["owner_id"], row["id"]))
        conn.execute("""UPDATE jobs SET status='failed',error_code=%s,lease_id=NULL,lease_expires_at=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (code, row["owner_id"], claim["id"]))


def process(db, claim):
    with db.connect() as conn:
        row = fence(conn, claim)
        if not row:
            return
        config = row["settings"]
        owner, book, run = row["owner_id"], row["book_id"], row["id"]
        if config["provider"] != db.settings.work_provider or (
            config["provider"] == "openai" and (config["analysis_model"] != db.settings.work_analysis_model
            or config["embedding_model"] != db.settings.work_embedding_model)
        ) or config["dimensions"] != db.settings.work_embedding_dimensions:
            raise Problem("work_config")
        conn.execute("UPDATE work_runs SET status='running',updated_at=clock_timestamp() WHERE id=%s", (run,))
        if row["phase"] == "split":
            source = sections(conn, owner, book)
            if text_hash(source) != row["text_hash"]:
                raise Problem("work_invalid")
            pieces = [(section["id"], start, end, content) for section in source
                      for start, end, content in split_text(section["content"], config["chunk_size"], config["overlap"])]
            if not pieces or len(pieces) > MAX_CHUNKS:
                raise Problem("work_limit")
            for position, (section, start, end, content) in enumerate(pieces):
                conn.execute("""INSERT INTO work_chunks (id,owner_id,book_id,run_id,section_id,position,start_char,end_char,content)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                             (uuid5(run, f"{section}:{start}:{end}"), owner, book, run, section, position, start, end, content))
            conn.execute("UPDATE work_runs SET phase='index' WHERE id=%s", (run,))
        chunks = chunk_rows(conn, row)
    embedder, analyzer = adapters(db.settings)
    for chunk in chunks:
        if chunk["embedding"] is not None:
            continue
        if not reserve_call(db, claim):
            return
        vector = validate_vector(embedder.embed(chunk["content"]), config["dimensions"])
        with db.connect() as conn:
            if not fence(conn, claim):
                return
            conn.execute("UPDATE work_chunks SET embedding=%s WHERE owner_id=%s AND run_id=%s AND id=%s",
                         (vector, owner, run, chunk["id"]))
            if vector_column(conn):
                encoded = "[" + ",".join(str(v) for v in vector) + "]"
                conn.execute("UPDATE work_chunks SET embedding_vector=%s::public.vector WHERE owner_id=%s AND run_id=%s AND id=%s",
                             (encoded, owner, run, chunk["id"]))
    with db.connect() as conn:
        if not fence(conn, claim):
            return
        conn.execute("UPDATE work_runs SET phase='analyze' WHERE id=%s", (run,))
        chunks = chunk_rows(conn, row)
    previous = []
    for chunk in chunks:
        if chunk["analysis"] is None:
            if not reserve_call(db, claim):
                return
            result = analyzer.analyze({"id": str(chunk["id"]), "content": chunk["content"]}, previous[-2:], config["genre"])
            verify_claims(result.claims, [chunk])
            analysis = result.model_dump(mode="json")
            with db.connect() as conn:
                if not fence(conn, claim):
                    return
                conn.execute("UPDATE work_chunks SET analysis=%s WHERE owner_id=%s AND run_id=%s AND id=%s",
                             (Jsonb(analysis), owner, run, chunk["id"]))
        else:
            analysis = chunk["analysis"]
        previous.append(analysis["summary"])
    with db.connect() as conn:
        if not fence(conn, claim):
            return
        conn.execute("UPDATE work_runs SET phase='verify' WHERE id=%s", (run,))
        chunks = chunk_rows(conn, row)
    if not reserve_call(db, claim):
        return
    result = analyzer.synthesize([{"id": str(c["id"]), "analysis": c["analysis"]} for c in chunks], config["genre"])
    verify_claims(result.claims, chunks)
    ids = {c["id"] for c in chunks}
    if any(not set(link.chunk_ids) <= ids for link in result.connections):
        raise Problem("work_invalid")
    with db.connect() as conn:
        if not fence(conn, claim):
            return
        conn.execute("""UPDATE work_runs SET status='ready',phase='complete',result=%s,error_code=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                     (Jsonb(result.model_dump(mode="json")), owner, run))
        conn.execute("""UPDATE jobs SET status='succeeded',progress=3,lease_id=NULL,lease_expires_at=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, claim["id"]))
        conn.execute("INSERT INTO job_results (owner_id,job_id,result) VALUES (%s,%s,%s)",
                     (owner, claim["id"], Jsonb({"chunks": len(chunks)})))


def source(db, owner, book, run, chunk):
    with db.connect() as conn:
        run_row(conn, owner, book, run)
        row = conn.execute("""SELECT c.id,c.section_id,c.position,c.start_char,c.end_char,c.content,
                              s.heading,s.page_number FROM work_chunks c JOIN book_sections s
                              ON (s.owner_id,s.book_id,s.id)=(c.owner_id,c.book_id,c.section_id)
                              WHERE c.owner_id=%s AND c.book_id=%s AND c.run_id=%s AND c.id=%s""",
                           (owner, book, run, chunk)).fetchone()
        if not row:
            raise Problem("not_found")
        return row


def search(db, owner, book, run, fields):
    embedder, _ = adapters(db.settings)
    with db.connect() as conn:
        row = run_row(conn, owner, book, run, locked=True)
        config = row["settings"]
        if row["status"] != "ready":
            raise Problem("work_not_ready")
        current_model = db.settings.work_embedding_model if db.settings.work_provider == "openai" else "fixture-concepts-v1"
        if (config["provider"], config["embedding_model"], config["dimensions"]) != (
            db.settings.work_provider, current_model, db.settings.work_embedding_dimensions
        ):
            raise Problem("work_vector")
        if row["requests"] >= config["max_requests"]:
            raise Problem("work_limit")
        conn.execute("UPDATE work_runs SET requests=requests+1 WHERE owner_id=%s AND id=%s", (owner, run))
    vector = validate_vector(embedder.embed(fields.query), config["dimensions"])
    with db.connect() as conn:
        run_row(conn, owner, book, run)
        base = """SELECT c.id,c.section_id,c.position,c.start_char,c.end_char,c.content,
                         s.heading,s.page_number"""
        joins = """ FROM work_chunks c JOIN book_sections s
                    ON (s.owner_id,s.book_id,s.id)=(c.owner_id,c.book_id,c.section_id)
                    WHERE c.owner_id=%s AND c.book_id=%s AND c.run_id=%s"""
        if vector_column(conn):
            encoded = "[" + ",".join(str(v) for v in vector) + "]"
            return conn.execute(base + """,1-(c.embedding_vector OPERATOR(public.<=>) %s::public.vector) AS score"""
                                + joins + """ AND c.embedding_vector IS NOT NULL
                                ORDER BY c.embedding_vector OPERATOR(public.<=>) %s::public.vector,c.position LIMIT %s""",
                                (encoded, owner, book, run, encoded, fields.limit)).fetchall()
        rows = conn.execute(base + ",c.embedding" + joins, (owner, book, run)).fetchall()
    for item in rows:
        other = validate_vector(item.pop("embedding"), config["dimensions"])
        item["score"] = sum(a * b for a, b in zip(vector, other)) / (
            math.sqrt(sum(a * a for a in vector)) * math.sqrt(sum(b * b for b in other)))
    return sorted(rows, key=lambda item: (-item["score"], item["position"]))[:fields.limit]
