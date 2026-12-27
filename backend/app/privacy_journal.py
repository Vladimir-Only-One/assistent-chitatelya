"""Durable, content-free local deletion journal, independent of PostgreSQL restores."""
import hashlib
import json
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .local_operations import OperationError, checked_path, private_directory

LOCK_ID = 13020001
KINDS = {"book", "section", "portrait", "preview", "preview_revoke", "synthetic_preview", "synthetic_revoke",
         "full_plan", "full_discussion"}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def chain_hash(previous, payload):
    return hashlib.sha256((previous + "\n" + payload).encode()).hexdigest()


def scalar(row, key):
    return row[key] if isinstance(row, dict) else row[0]


def identity(conn):
    row = conn.execute("SELECT id, current_database() AS database FROM privacy_installation").fetchone()
    if isinstance(row, dict):
        return str(row["id"]), row["database"]
    return str(row[0]), row[1]


@contextmanager
def journal(directory, installation, database, create=False):
    directory = checked_path(Path(directory))
    created = False
    if not directory.exists():
        if not create:
            raise OperationError("Deletion journal is unavailable. Manual reconciliation is required.")
        try:
            private_directory(directory)
        except OSError:
            raise OperationError("Deletion journal directory cannot be created.") from None
        created = True
    if not directory.is_dir():
        raise OperationError("Invalid deletion journal directory.")
    if not created and (directory / "INCOMPLETE").exists():
        raise OperationError("Deletion journal initialization is incomplete.")
    path = checked_path(directory / "deletions.sqlite3")
    if not path.exists() and not create:
        raise OperationError("Deletion journal is unavailable. Manual reconciliation is required.")
    try:
        db = sqlite3.connect(path.as_uri() + ("?mode=rwc" if create else "?mode=rw"), uri=True, timeout=10)
        try:
            db.execute("PRAGMA synchronous=FULL")
            if create:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS meta (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), installation TEXT NOT NULL,
                        database_name TEXT NOT NULL, journal_id TEXT NOT NULL, started TEXT NOT NULL,
                        head TEXT NOT NULL, sequence INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS batches (
                        sequence INTEGER PRIMARY KEY, batch_id TEXT UNIQUE NOT NULL,
                        payload TEXT NOT NULL, digest TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS outcomes (
                        batch_id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('committed','aborted')));
                """)
                db.execute("""INSERT OR IGNORE INTO meta VALUES
                    (1,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),'',0)""",
                           (installation, database, str(uuid4())))
                db.commit()
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise OperationError("Deletion journal integrity check failed.")
            meta = db.execute("SELECT installation,database_name,journal_id,started,head,sequence FROM meta").fetchone()
            if not meta or meta[:2] != (installation, database):
                raise OperationError("Deletion journal belongs to another installation or source database.")
            previous, sequence = "", 0
            for seq, payload, digest in db.execute("SELECT sequence,payload,digest FROM batches ORDER BY sequence"):
                sequence += 1
                if seq != sequence or chain_hash(previous, payload) != digest:
                    raise OperationError("Deletion journal chain is incomplete.")
                previous = digest
            if (previous, sequence) != (meta[4], meta[5]):
                raise OperationError("Deletion journal chain is incomplete.")
            if created:
                (directory / "INCOMPLETE").unlink()
            yield db, meta
        finally:
            db.close()
    except (sqlite3.Error, OSError):
        raise OperationError("Deletion journal is unavailable or invalid.") from None


def prepare_commit(conn, directory):
    # Avoid creating a transaction on an idle connection or interfering with migrations.
    if conn.info.transaction_status != __import__("psycopg").pq.TransactionStatus.INTRANS:
        return None
    exists = conn.execute("SELECT to_regclass('privacy_delete_outbox') AS name").fetchone()["name"]
    if not exists:
        return None
    rows = conn.execute("""SELECT owner_id,kind,object_id,occurred_at FROM privacy_delete_outbox
        WHERE transaction_id=txid_current_if_assigned() ORDER BY owner_id,kind,object_id""").fetchall()
    if not rows:
        return None
    # Held until PostgreSQL commit. Backup and reconciliation use the same lock.
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
    installation, database = identity(conn)
    batch = str(uuid4())
    events = [{"owner": str(r["owner_id"]), "kind": r["kind"], "id": str(r["object_id"]),
               "time": r["occurred_at"].isoformat()} for r in rows]
    with journal(directory, installation, database, create=True) as (store, meta):
        payload = canonical({"batch": batch, "events": events})
        digest = chain_hash(meta[4], payload)
        store.execute("INSERT INTO batches VALUES (?,?,?,?)", (meta[5] + 1, batch, payload, digest))
        store.execute("UPDATE meta SET head=?,sequence=? WHERE singleton=1", (digest, meta[5] + 1))
        store.commit()
    conn.execute("INSERT INTO privacy_journal_commits VALUES (%s)", (batch,))
    conn.execute("DELETE FROM privacy_delete_outbox WHERE transaction_id=txid_current_if_assigned()")
    return directory, installation, database, batch


def finish_commit(directory, installation, database, batch):
    try:
        with journal(directory, installation, database) as (store, _):
            store.execute("INSERT OR IGNORE INTO outcomes VALUES (?,'committed')", (batch,))
            store.commit()
    except OperationError:
        # PostgreSQL already committed. The source marker resolves this on the next review.
        logging.getLogger(__name__).warning("Deletion journal outcome needs reconciliation.")


def checkpoint(conn, directory):
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
    if conn.execute("SELECT 1 FROM privacy_delete_outbox LIMIT 1").fetchone():
        raise OperationError("Unexported deletion records exist. Manual reconciliation is required.")
    installation, database = identity(conn)
    with journal(directory, installation, database, create=True) as (_, meta):
        return {"journal_id": meta[2], "installation": installation, "source_database": database,
                "started": meta[3], "sequence": meta[5], "head": meta[4]}


def events_since(conn, directory, baseline):
    """Resolve interrupted batches using the original source database, never the restore."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
    if conn.execute("SELECT 1 FROM privacy_delete_outbox LIMIT 1").fetchone():
        raise OperationError("Unexported deletion records exist. Manual reconciliation is required.")
    installation, database = identity(conn)
    if not baseline or (installation, database) != (baseline["installation"], baseline["source_database"]):
        raise OperationError("Backup has no matching deletion history. Manual reconciliation is required.")
    with journal(directory, installation, database) as (store, meta):
        if meta[2] != baseline["journal_id"] or meta[5] < baseline["sequence"]:
            raise OperationError("Backup journal is missing or has been replaced.")
        if baseline["sequence"]:
            row = store.execute("SELECT digest FROM batches WHERE sequence=?", (baseline["sequence"],)).fetchone()
            if not row or row[0] != baseline["head"]:
                raise OperationError("Backup journal checkpoint does not match.")
        elif baseline["head"] != "":
            raise OperationError("Invalid journal checkpoint.")
        pending = {}
        for (batch,) in store.execute("""SELECT b.batch_id FROM batches b LEFT JOIN outcomes o
                ON b.batch_id=o.batch_id WHERE o.batch_id IS NULL""").fetchall():
            committed = conn.execute("SELECT 1 FROM privacy_journal_commits WHERE batch_id=%s", (batch,)).fetchone()
            pending[batch] = bool(committed)
        events = []
        for batch, payload, outcome in store.execute("""SELECT b.batch_id,b.payload,o.state FROM batches b
                LEFT JOIN outcomes o ON b.batch_id=o.batch_id WHERE b.sequence>? ORDER BY b.sequence""",
                                                   (baseline["sequence"],)):
            if outcome == "committed" or (outcome is None and pending[batch]):
                events.extend(json.loads(payload)["events"])
        return events
