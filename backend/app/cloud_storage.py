"""Cloud storage provisioning and checks. Never recreate a missing journal at startup."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from .config import Settings, privacy_journal_path
from .db import Database, schema_ready
from .local_errors import OperationError
from .local_operations import checked_path
from .privacy_journal import identity, journal


def paths(settings):
    root = settings.cloud_storage_root
    if settings.access_mode != "cloud" or root is None or not root.is_absolute():
        raise OperationError("Cloud storage root must be an explicit absolute path.")
    root = checked_path(root)
    books = checked_path(settings.book_storage_dir)
    if not settings.book_storage_dir.is_absolute() or settings.privacy_journal_dir is None:
        raise OperationError("Explicit absolute cloud storage paths are required.")
    if not settings.privacy_journal_dir.is_absolute():
        raise OperationError("The journal path must be absolute.")
    deletions = checked_path(privacy_journal_path(books, settings.privacy_journal_dir))
    if books != root / "books" or deletions != root / "privacy-journal":
        raise OperationError("Cloud paths must be books and privacy-journal under the storage root.")
    return root, books, deletions


def check(settings, db):
    root, books, deletions = paths(settings)
    if not all(p.is_dir() for p in (root, books, deletions)):
        raise OperationError("Cloud storage is unavailable. Do not initialize an existing installation.")
    with db.connect() as conn:
        if not schema_ready(conn):
            raise OperationError("Cloud database schema is not ready.")
        installation, database = identity(conn)
        with journal(deletions, installation, database):
            pass
    # Verify write access without retaining a file or changing any book.
    for directory in (books, deletions):
        try:
            with tempfile.TemporaryFile(dir=directory):
                pass
        except OSError:
            raise OperationError("Cloud storage is not writable.") from None
    return {"storage": "ready", "journal": "ready"}


def initialize_new(settings, db):
    root, books, deletions = paths(settings)
    if not root.is_dir() or books.exists() or deletions.exists():
        raise OperationError("Initialize only a new installation on an existing storage volume.")
    with db.connect() as conn:
        if not schema_ready(conn):
            raise OperationError("Apply migrations first.")
        # Serialize provisioning and refuse a database containing user material.
        conn.execute("SELECT pg_advisory_xact_lock(15030001)")
        from psycopg import sql
        tables = [r["table_name"] for r in conn.execute("""SELECT table_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND column_name='owner_id' ORDER BY table_name""")]
        for table in sorted(set(tables) | {"ai_usage", "privacy_delete_outbox"}):
            condition = sql.SQL(" WHERE owner_id IS NOT NULL") if table in tables else sql.SQL("")
            if conn.execute(sql.SQL("SELECT 1 FROM {}{} LIMIT 1").format(sql.Identifier(table), condition)).fetchone():
                raise OperationError("Database is not empty. Use a reviewed migration procedure.")
        users = conn.execute("SELECT username FROM users").fetchall()
        if [row["username"] for row in users] != ["local-test"]:
            raise OperationError("New installation must contain only the initial local profile.")
        installation, database = identity(conn)
        books.mkdir(mode=0o700)
        with journal(deletions, installation, database, create=True):
            pass
    return check(settings, db)


def main():
    parser = argparse.ArgumentParser(description="Cloud storage administration")
    parser.add_argument("action", choices=("check", "initialize-new"))
    parser.add_argument("--confirm-new-installation", action="store_true")
    args = parser.parse_args()
    try:
        settings = Settings()
        db = Database(settings, runtime=True)
        if args.action == "initialize-new":
            if not args.confirm_new_installation:
                raise OperationError("Explicit confirmation is required.")
            result = initialize_new(settings, db)
        else:
            result = check(settings, db)
        print(json.dumps(result))
    except Exception:
        print("Cloud storage operation failed. Check configuration and protected storage offline.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
