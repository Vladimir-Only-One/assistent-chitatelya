import hashlib
import re
from pathlib import PureWindowsPath
from uuid import UUID, uuid4, uuid5

from psycopg.types.json import Jsonb

from . import jobs
from .book_extract import extract_book
from .book_storage import BookStorage
from .db import consume_request, lock_owner
from .errors import Problem

FIELDS = """id, title, author, edition, language, format, original_name, size_bytes, sha256,
            status, error_code, version, source_metadata, created_at, updated_at, processed_at"""


def book_row(conn, owner, book_id, *, locked=False):
    row = conn.execute(f"SELECT {FIELDS}, storage_key FROM books WHERE owner_id=%s AND id=%s" +
                       (" FOR UPDATE" if locked else ""), (owner, book_id)).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def public(row):
    return {key: value for key, value in row.items() if key != "storage_key"}


def storage(db):
    return BookStorage(db.settings.book_storage_dir)


def file_format(filename, content, limit):
    if not filename or len(filename) > 250 or re.search(r"[\x00-\x1f\x7f]", filename):
        raise Problem("book_format")
    name = PureWindowsPath(filename.replace("/", "\\")).name
    if name != filename or name in (".", "..") or not content:
        raise Problem("book_format")
    if len(content) > limit:
        raise Problem("book_size")
    extension = name.rsplit(".", 1)[-1].lower()
    if extension not in ("txt", "epub", "pdf"):
        raise Problem("book_format")
    detected = "pdf" if content.startswith(b"%PDF-") else "epub" if content.startswith(b"PK") else "txt"
    if extension != detected:
        raise Problem("book_format")
    return name, extension


def enqueue(conn, db, owner, book_id):
    jobs.job_capacity(conn, db, owner)
    consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
    job = conn.execute("""INSERT INTO jobs (owner_id,request_key,type,params,max_attempts)
                          VALUES (%s,%s,'book',%s,%s) RETURNING id""",
                       (owner, uuid4(), Jsonb({"book_id": str(book_id)}), db.settings.jobs_max_attempts)).fetchone()
    conn.execute("INSERT INTO book_jobs VALUES (%s,%s,%s)", (owner, book_id, job["id"]))


def upload(db, owner, filename, content, fields):
    name, format = file_format(filename, content, db.settings.book_max_bytes)
    checksum = hashlib.sha256(content).hexdigest()
    key = uuid4()
    store = storage(db)
    written = False
    try:
        with db.connect() as conn:
            lock_owner(conn, owner)
            duplicate = conn.execute(f"SELECT {FIELDS} FROM books WHERE owner_id=%s AND sha256=%s", (owner, checksum)).fetchone()
            if duplicate:
                return {"book": duplicate, "duplicate": True}
            store.write(key, content)
            written = True
            book_id = uuid4()
            conn.execute("""INSERT INTO books (id,owner_id,title,author,edition,language,format,original_name,
                            size_bytes,sha256,storage_key,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued')""",
                         (book_id, owner, fields.title, fields.author, fields.edition, fields.language, format,
                          name, len(content), checksum, key))
            enqueue(conn, db, owner, book_id)
            result = public(book_row(conn, owner, book_id))
        return {"book": result, "duplicate": False}
    except Exception:
        if written:
            store.delete(key)
        raise


def listing(db, owner, query="", format=None):
    with db.connect() as conn:
        rows = conn.execute(f"SELECT {FIELDS} FROM books WHERE owner_id=%s ORDER BY updated_at DESC,id", (owner,)).fetchall()
    term = query.strip().casefold()
    return [row for row in rows if (not format or row["format"] == format)
            and (not term or term in row["title"].casefold() or term in row["author"].casefold())]


def detail(db, owner, book_id):
    with db.connect() as conn:
        row = public(book_row(conn, owner, book_id))
        sections = conn.execute("""SELECT id,position,heading,page_number,char_length(content) AS chars
                                   FROM book_sections WHERE owner_id=%s AND book_id=%s ORDER BY position""",
                                (owner, book_id)).fetchall()
        return {**row, "sections": sections}


def edit(db, owner, book_id, fields):
    with db.connect() as conn:
        row = book_row(conn, owner, book_id, locked=True)
        if row["version"] != fields.version:
            raise Problem("book_version")
        if row["status"] in ("deleting", "delete_failed"):
            raise Problem("conflict")
        conn.execute("""UPDATE books SET title=%s,author=%s,edition=%s,language=%s,version=version+1,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                     (fields.title, fields.author, fields.edition, fields.language, owner, book_id))
    return detail(db, owner, book_id)


def section_text(db, owner, book_id, section_id, offset, limit):
    with db.connect() as conn:
        book = book_row(conn, owner, book_id)
        if book["status"] != "ready":
            raise Problem("book_not_ready")
        row = conn.execute("""SELECT id,position,heading,page_number,char_length(content) AS chars,
                              substring(content FROM %s FOR %s) AS content FROM book_sections
                              WHERE owner_id=%s AND book_id=%s AND id=%s""",
                           (offset + 1, limit, owner, book_id, section_id)).fetchone()
        if row is None:
            raise Problem("not_found")
        return {**row, "offset": offset}


def page_end(text, limit):
    """Return a page ending after whitespace, or None for an oversized word."""
    if len(text) <= limit:
        return len(text)
    boundaries = list(re.finditer(r"\s+", text[:limit]))
    return boundaries[-1].end() if boundaries else None


def section_page(db, owner, book_id, section_id, offset, limit):
    """Read a word-aligned page. Exact source/consent slices use section_text."""
    with db.connect() as conn:
        book = book_row(conn, owner, book_id)
        if book["status"] != "ready":
            raise Problem("book_not_ready")
        row = conn.execute("""WITH section AS (
            SELECT id,position,heading,page_number,content FROM book_sections
            WHERE owner_id=%s AND book_id=%s AND id=%s
        ), positioned AS (
            SELECT *, CASE
                WHEN %s >= char_length(content) THEN char_length(content)
                WHEN %s = 0 OR substring(content FROM %s FOR 1) ~ '[[:space:]]'
                    OR substring(content FROM %s FOR 1) ~ '[[:space:]]' THEN %s
                ELSE char_length(regexp_replace(left(content, %s), '[^[:space:]]+$', ''))
            END AS start FROM section
        ) SELECT id,position,heading,page_number,char_length(content) AS chars,
                 start AS offset,substring(content FROM start+1 FOR %s) AS content
          FROM positioned""", (owner, book_id, section_id, offset, offset, offset,
                               offset + 1, offset, offset, limit + 1)).fetchone()
        if row is None:
            raise Problem("not_found")
        content = row["content"]
        end = page_end(content, limit)
        if end is None:
            # A single word exceeds the page size. Preserve it in full.
            tail = conn.execute("""SELECT substring(content FROM %s) AS content FROM book_sections
                WHERE owner_id=%s AND book_id=%s AND id=%s""",
                (row["offset"] + 1, owner, book_id, section_id)).fetchone()["content"]
            match = re.search(r"\s+", tail)
            end = match.end() if match else len(tail)
            content = tail
        return {**row, "content": content[:end]}


def reprocess(db, owner, book_id):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = book_row(conn, owner, book_id, locked=True)
        if row["status"] not in ("ready", "failed"):
            raise Problem("conflict")
        if conn.execute("SELECT 1 FROM work_runs WHERE owner_id=%s AND book_id=%s AND status IN ('queued','running')",
                        (owner, book_id)).fetchone():
            raise Problem("conflict")
        if conn.execute("SELECT 1 FROM reading_essays WHERE owner_id=%s AND book_id=%s AND status IN ('queued','running')",
                        (owner, book_id)).fetchone():
            raise Problem("conflict")
        # Check before changing status or enqueuing. The worker verifies again before reading.
        storage(db).read_verified(row["storage_key"], row["sha256"])
        enqueue(conn, db, owner, book_id)
        conn.execute("""UPDATE books SET status='queued',error_code=NULL,version=version+1,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND id=%s""", (owner, book_id))
    return detail(db, owner, book_id)


def remove(db, owner, book_id):
    with db.connect() as conn:
        row = book_row(conn, owner, book_id, locked=True)
        key = row["storage_key"]
        conn.execute("""UPDATE books SET status='deleting',updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                     (owner, book_id))
        conn.execute("""DELETE FROM jobs WHERE owner_id=%s AND id IN
                        (SELECT job_id FROM book_jobs WHERE owner_id=%s AND book_id=%s)""", (owner, owner, book_id))
    try:
        storage(db).delete(key)
    except Problem:
        with db.connect() as conn:
            conn.execute("UPDATE books SET status='delete_failed',error_code='book_storage' WHERE owner_id=%s AND id=%s",
                         (owner, book_id))
        raise
    with db.connect() as conn:
        from .discussion import erase_for_book
        from .db import lock_owner
        lock_owner(conn, owner)
        erase_for_book(conn, owner, book_id)
        conn.execute("DELETE FROM books WHERE owner_id=%s AND id=%s AND status='deleting'", (owner, book_id))


def fail_claim(db, claim):
    owner = claim["owner_id"]
    book_id = UUID(claim["params"]["book_id"])
    with db.connect() as conn:
        book = conn.execute("SELECT id FROM books WHERE owner_id=%s AND id=%s FOR UPDATE", (owner, book_id)).fetchone()
        if not book:
            return
        failed = conn.execute(
            f"""UPDATE jobs SET status='failed',error_code='job_error',lease_id=NULL,lease_expires_at=NULL,
                updated_at=clock_timestamp() WHERE {jobs.CURRENT_LEASE} RETURNING id""", jobs.lease_params(claim),
        ).fetchone()
        if failed:
            conn.execute("""UPDATE books SET status='failed',error_code='job_error',version=version+1,
                            updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, book_id))


def process(db, claim):
    owner, job_id = claim["owner_id"], claim["id"]
    book_id = UUID(claim["params"]["book_id"])
    with db.connect() as conn:
        row = book_row(conn, owner, book_id, locked=True)
        lease = conn.execute(f"SELECT id FROM jobs WHERE {jobs.CURRENT_LEASE} FOR UPDATE", jobs.lease_params(claim)).fetchone()
        if not lease or row["status"] not in ("queued", "processing"):
            return
        conn.execute("UPDATE books SET status='processing',updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                     (owner, book_id))
    try:
        content = storage(db).read_verified(row["storage_key"], row["sha256"])
        sections, metadata = extract_book(row["format"], content)
        failure = None
    except Problem as error:
        sections, metadata, failure = [], {}, error.code
    except Exception:
        sections, metadata, failure = [], {}, "book_damaged"
    with db.connect() as conn:
        current = conn.execute("SELECT id FROM books WHERE owner_id=%s AND id=%s FOR UPDATE", (owner, book_id)).fetchone()
        lease = conn.execute(f"SELECT id FROM jobs WHERE {jobs.CURRENT_LEASE} FOR UPDATE", jobs.lease_params(claim)).fetchone()
        if not current or not lease:
            return
        existing = conn.execute("""SELECT heading,page_number,content FROM book_sections
                                   WHERE owner_id=%s AND book_id=%s ORDER BY position""", (owner, book_id)).fetchall()
        if not failure and existing and existing != sections:
            failure = "book_reprocess_changed"
        if failure:
            # Keep previously extracted text and all derived history available on a failed retry.
            conn.execute("""UPDATE books SET status=%s,error_code=%s,version=version+1,updated_at=clock_timestamp()
                            WHERE owner_id=%s AND id=%s""", ("ready" if existing else "failed", failure, owner, book_id))
            conn.execute("""UPDATE jobs SET status='failed',error_code=%s,lease_id=NULL,lease_expires_at=NULL,
                            updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (failure, owner, job_id))
            return
        if not existing:
            for index, section in enumerate(sections):
                conn.execute("""INSERT INTO book_sections (id,owner_id,book_id,position,heading,page_number,content)
                                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                             (uuid5(book_id, str(index)), owner, book_id, index, section["heading"],
                              section["page_number"], section["content"]))
        conn.execute("""UPDATE books SET status='ready',error_code=NULL,processed_at=clock_timestamp(),
                        updated_at=clock_timestamp(),version=version+1,edition=COALESCE(edition,%s),
                        language=COALESCE(language,%s),source_metadata=%s WHERE owner_id=%s AND id=%s""",
                     (metadata.get("date"), metadata.get("language", "")[:40] or None, Jsonb(metadata), owner, book_id))
        conn.execute("""UPDATE jobs SET status='succeeded',progress=3,checkpoint='{}',lease_id=NULL,
                        lease_expires_at=NULL,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, job_id))
        conn.execute("INSERT INTO job_results (owner_id,job_id,result) VALUES (%s,%s,%s)",
                     (owner, job_id, Jsonb({"sections": len(sections)})))
