"""Review and replay deletion records only into a guarded isolated restore."""
import json
import time
from uuid import UUID

from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from . import portrait
from .local_operations import (OperationError, RESTORE_NAME, checked_path, connect_local, digest,
                               journal_directory, local_connection, outside_project, path_fingerprint, restore_admin,
                               verify_backup)
from .privacy_journal import KINDS, events_since


def ids(conn, table, owner, values):
    if not values:
        return []
    if not conn.execute("SELECT to_regclass(%s) AS name", (table,)).fetchone()["name"]:
        return []
    query = sql.SQL("SELECT id FROM {} WHERE owner_id=%s AND id=ANY(%s::uuid[])").format(sql.Identifier(table))
    return [r["id"] for r in conn.execute(query, (owner, list(values)))]


def count(conn, query, params):
    return conn.execute(query, params).fetchone()["n"]


def make_plan(conn, owner, events):
    grouped = {kind: set() for kind in KINDS}
    for event in events:
        try:
            if UUID(event["owner"]) != owner or event["kind"] not in grouped:
                raise ValueError()
            grouped[event["kind"]].add(UUID(event["id"]))
        except (ValueError, KeyError, TypeError):
            raise OperationError("Journal contains another owner or an invalid event. Review manually.") from None
    tables = {"book": "books", "section": "book_sections", "portrait": "portrait_items",
              "preview": "real_reading_previews", "preview_revoke": "real_reading_previews",
              "synthetic_preview": "reading_privacy_previews", "synthetic_revoke": "reading_privacy_previews",
              "full_plan": "full_reading_plans", "full_discussion": "full_reading_discussion_turns"}
    existing = {k: ids(conn, table, owner, grouped[k]) for k, table in tables.items()}
    section_books = []
    if existing["section"]:
        section_books = [r["book_id"] for r in conn.execute("""SELECT DISTINCT book_id FROM book_sections
            WHERE owner_id=%s AND id=ANY(%s::uuid[])""", (owner, existing["section"]))]
    affected_books = list(set(existing["book"] + section_books))
    params = (owner, affected_books, existing["portrait"])
    dependent_essays = count(conn, """SELECT count(*) AS n FROM reading_essays e WHERE e.owner_id=%s AND
        (e.book_id=ANY(%s::uuid[]) OR EXISTS (SELECT 1 FROM reading_context c
        WHERE (c.owner_id,c.essay_id)=(e.owner_id,e.id) AND c.item_id=ANY(%s::uuid[])))""", params)
    dependencies = {
        "full_plans": len(existing["full_plan"]),
        "full_discussion_turns": len(existing["full_discussion"]),
        "books_to_invalidate": len(affected_books),
        "reading_essays": dependent_essays,
        "work_runs": count(conn, "SELECT count(*) AS n FROM work_runs WHERE owner_id=%s AND book_id=ANY(%s::uuid[])",
                           (owner, affected_books)),
        "book_jobs": count(conn, """SELECT count(DISTINCT job_id) AS n FROM book_jobs
            WHERE owner_id=%s AND book_id=ANY(%s::uuid[])""", (owner, affected_books)),
        "real_previews": count(conn, """SELECT count(*) AS n FROM real_reading_previews p WHERE p.owner_id=%s AND
            (p.book_id=ANY(%s::uuid[]) OR p.id=ANY(%s::uuid[]) OR p.id IN
             (SELECT preview_id FROM real_reading_preview_items WHERE owner_id=p.owner_id AND item_id=ANY(%s::uuid[])))""",
                               (owner, affected_books, list(set(existing["preview"] + existing["preview_revoke"])),
                                existing["portrait"])),
    }
    return existing, {"events": len(events), "present": {k: len(v) for k, v in existing.items()},
                      "dependencies": dependencies,
                      "coverage": "books_sections_portrait_previews_full_reading",
                      "manual_review": "Other deletion categories and pre-journal history require separate review."}


def invalidate_book_derivatives(conn, owner, book):
    from .discussion import erase_for_book
    erase_for_book(conn, owner, book)
    conn.execute("""DELETE FROM jobs WHERE owner_id=%s AND id IN
        (SELECT job_id FROM book_jobs WHERE owner_id=%s AND book_id=%s)""", (owner, owner, book))
    conn.execute("DELETE FROM work_runs WHERE owner_id=%s AND book_id=%s", (owner, book))


def apply_events(conn, owner, existing, storage):
    files = []
    if existing["full_plan"]:
        from .discussion import erase_for_essays
        essays = conn.execute("""SELECT essay_id FROM full_reading_plans WHERE owner_id=%s
            AND id=ANY(%s::uuid[]) AND essay_id IS NOT NULL""", (owner, existing["full_plan"])).fetchall()
        erase_for_essays(conn, owner, [e["essay_id"] for e in essays])
        conn.execute("DELETE FROM full_reading_plans WHERE owner_id=%s AND id=ANY(%s::uuid[])",
                     (owner, existing["full_plan"]))
    if existing["full_discussion"]:
        conn.execute("DELETE FROM full_reading_discussion_turns WHERE owner_id=%s AND id=ANY(%s::uuid[])",
                     (owner, existing["full_discussion"]))
    for book in existing["book"]:
        row = conn.execute("SELECT storage_key,sha256 FROM books WHERE owner_id=%s AND id=%s",
                           (owner, book)).fetchone()
        path = checked_path(storage / "books" / str(row["storage_key"]))
        if path.exists() and (not path.is_file() or digest(path) != row["sha256"]):
            raise OperationError("Restored book file does not match its database record.")
        files.append(path)
        invalidate_book_derivatives(conn, owner, book)
        conn.execute("DELETE FROM books WHERE owner_id=%s AND id=%s", (owner, book))
    for section in existing["section"]:
        row = conn.execute("SELECT book_id FROM book_sections WHERE owner_id=%s AND id=%s",
                           (owner, section)).fetchone()
        if row:
            # Work analysis can contain text from the removed section.
            invalidate_book_derivatives(conn, owner, row["book_id"])
            conn.execute("DELETE FROM book_sections WHERE owner_id=%s AND id=%s", (owner, section))
    for item in existing["portrait"]:
        row = conn.execute("SELECT version FROM portrait_items WHERE owner_id=%s AND id=%s",
                           (owner, item)).fetchone()
        if row:
            portrait.delete_locked(conn, owner, item, row["version"])
    for preview in existing["preview"]:
        conn.execute("DELETE FROM real_reading_previews WHERE owner_id=%s AND id=%s", (owner, preview))
    for preview in existing["preview_revoke"]:
        conn.execute("""UPDATE real_reading_previews SET state='revoked',payload=jsonb_build_object(
            'policy_version',payload->'policy_version','price_version',payload->'price_version')
            WHERE owner_id=%s AND id=%s""", (owner, preview))
    for preview in existing["synthetic_preview"]:
        conn.execute("DELETE FROM reading_privacy_previews WHERE owner_id=%s AND id=%s", (owner, preview))
    for preview in existing["synthetic_revoke"]:
        conn.execute("""UPDATE reading_privacy_previews SET state='revoked',revoked_at=clock_timestamp()
            WHERE owner_id=%s AND id=%s""", (owner, preview))
    return files


def expiry_counts(conn, owner):
    return {"expired_payloads": count(conn, """SELECT count(*) AS n FROM real_reading_previews
               WHERE owner_id=%s AND expires_at<=now() AND payload ? 'messages'""", (owner,)),
            "old_previews": count(conn, """SELECT count(*) AS n FROM real_reading_previews
               WHERE owner_id=%s AND created_at<now()-interval '24 hours'""", (owner,)),
            "old_synthetic_previews": count(conn, """SELECT count(*) AS n FROM reading_privacy_previews p
               WHERE owner_id=%s AND created_at<now()-interval '24 hours' AND NOT EXISTS
               (SELECT 1 FROM reading_consent_runs r WHERE (r.owner_id,r.preview_id)=(p.owner_id,p.id))""",
                                            (owner,))}


def reconcile(source_dsn, source_storage, binary, backup, target_name, target_storage, owner,
              apply=False, confirm_target=None, *, target_admin_dsn=None):
    source_name = local_connection(source_dsn)["dbname"]
    if not RESTORE_NAME.fullmatch(target_name) or target_name == source_name:
        raise OperationError("An isolated reader_restore_ target is required.")
    if apply and confirm_target != target_name:
        raise OperationError("Explicit confirmation of the exact target database is required.")
    backup = checked_path(backup)
    manifest = verify_backup(backup, binary)
    baseline = manifest.get("privacy_checkpoint")
    if not baseline:
        if apply:
            raise OperationError("Backup predates the journal. Manual reconciliation is required.")
        return {"status": "manual_review_required", "reason": "Backup has no deletion journal checkpoint."}
    target_storage = outside_project(target_storage)
    source_storage = checked_path(source_storage)
    if any(target_storage == p or p in target_storage.parents or target_storage in p.parents
           for p in (backup, source_storage, checked_path(journal_directory(source_storage)))):
        raise OperationError("Target storage overlaps the source, backup or journal.")
    if (target_storage / "INCOMPLETE").exists():
        raise OperationError("Restore is incomplete.")
    try:
        marker = json.loads(checked_path(target_storage / ".privacy-restore.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise OperationError("Target is not a guarded isolated restore.") from None
    books_dir = checked_path(target_storage / "books")
    if not books_dir.is_dir():
        raise OperationError("Restored book directory is missing.")
    with connect_local(source_dsn, connect_timeout=5) as source:
        try:
            events = events_since(source, journal_directory(source_storage), baseline)
        except OperationError:
            if apply:
                raise
            return {"status": "manual_review_required", "reason": "Journal unavailable or does not match the backup."}
        target_dsn = make_conninfo(restore_admin(source_dsn, target_admin_dsn), dbname=target_name)
        with connect_local(target_dsn, connect_timeout=5, row_factory=dict_row) as target:
            guard = target.execute("SELECT * FROM privacy_restore_guard WHERE singleton").fetchone()
            if (not guard or str(guard["token"]) != marker.get("token")
                    or guard["backup_hash"] != digest(backup / "manifest.json")
                    or guard["source_database"] != source_name
                    or guard["storage_hash"] != path_fingerprint(target_storage)):
                raise OperationError("Target guard does not match the backup and storage.")
            owners = [r["id"] for r in target.execute("SELECT id FROM users")]
            if owners != [owner]:
                raise OperationError("Target must contain only the explicitly selected owner.")
            existing, plan = make_plan(target, owner, events)
            plan["expiry"] = expiry_counts(target, owner)
            if not apply:
                return {"status": "plan_only", **plan}
            # A just-closed restore connection can briefly remain in pg_stat_activity.
            # Never terminate another connection; only allow a short time for it to disappear.
            for attempt in range(10):
                target.execute("SELECT pg_stat_clear_snapshot()")
                active = target.execute("""SELECT count(*) AS n FROM pg_stat_activity
                    WHERE datname=current_database() AND pid<>pg_backend_pid()""").fetchone()["n"]
                if not active:
                    break
                time.sleep(0.1)
            if active:
                raise OperationError("Stop all other connections to the isolated target before applying.")
            target.execute("UPDATE privacy_restore_guard SET state='isolated' WHERE singleton")
            target.commit()
            target.execute("SELECT set_config('reader.privacy_reconcile','on',true)")
            files = apply_events(target, owner, existing, target_storage)
            target.execute("""UPDATE real_reading_previews SET payload=jsonb_build_object(
                'policy_version',payload->'policy_version','price_version',payload->'price_version')
                WHERE owner_id=%s AND expires_at<=now() AND payload ? 'messages'""", (owner,))
            target.execute("""DELETE FROM real_reading_previews WHERE owner_id=%s
                AND created_at<now()-interval '24 hours'""", (owner,))
            target.execute("""DELETE FROM reading_privacy_previews p WHERE owner_id=%s
                AND created_at<now()-interval '24 hours' AND NOT EXISTS
                (SELECT 1 FROM reading_consent_runs r WHERE (r.owner_id,r.preview_id)=(p.owner_id,p.id))""", (owner,))
            for path in files:
                path.unlink(missing_ok=True)
            target.execute("UPDATE privacy_restore_guard SET state='reconciled' WHERE singleton")
            return {"status": "applied_to_isolated_target", **plan}
