from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .config import Settings, privacy_journal_path
from .errors import Problem

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
SCHEMA_VERSION = 34
DEMO_SCHEMA = "reader_public_demo"


class JournalConnection(psycopg.Connection):
    """Persist deletion intent outside PostgreSQL before committing the transaction."""

    def commit(self):
        from .privacy_journal import prepare_commit, finish_commit
        from .local_operations import OperationError
        batch = None
        try:
            batch = prepare_commit(self, self.journal_directory)
            super().commit()
        except OperationError:
            self.rollback()
            self.close()
            raise Problem("privacy_journal_unavailable") from None
        except Exception:
            self.rollback()
            self.close()
            raise
        if batch:
            # A crash here leaves a pending entry resolved against the source DB marker.
            finish_commit(*batch)


class Database:
    def __init__(self, settings: Settings, *, runtime=False):
        self.settings = settings
        self.runtime = runtime

    def connect(self):
        directory = privacy_journal_path(self.settings.book_storage_dir, self.settings.privacy_journal_dir)
        conn = JournalConnection.connect(
            self.settings.database_url.get_secret_value(), connect_timeout=3, row_factory=dict_row,
            **({"options": f"-c search_path={DEMO_SCHEMA},pg_catalog"} if self.settings.public_demo_enabled else {}),
        )
        conn.journal_directory = directory
        if self.settings.public_demo_enabled:
            try:
                conn.autocommit = True
                if conn.execute("SELECT current_schema() AS name").fetchone()["name"] != DEMO_SCHEMA:
                    raise psycopg.OperationalError("Public demo schema is unavailable.")
                conn.autocommit = False
            except Exception:
                conn.close()
                raise
        if self.runtime:
            try:
                # The guard must not start a transaction before callers set isolation.
                conn.autocommit = True
                if not runtime_target_allowed(conn):
                    raise psycopg.OperationalError("Isolated restore requires reconciliation.")
                conn.autocommit = False
            except Exception:
                conn.close()
                raise
        return conn


def migrate(db: Database) -> None:
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(11010401)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version integer PRIMARY KEY)")
        applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        if any(version > SCHEMA_VERSION for version in applied):
            raise RuntimeError("Database schema is newer than this application")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version not in applied:
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))


def schema_ready(conn) -> bool:
    conn.execute("SET LOCAL statement_timeout = '2s'")
    if not conn.execute("SELECT to_regclass('schema_migrations') AS table_name").fetchone()["table_name"]:
        return False
    versions = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
    return versions == set(range(1, SCHEMA_VERSION + 1)) and runtime_target_allowed(conn)


def runtime_target_allowed(conn) -> bool:
    if not conn.execute("SELECT to_regclass('privacy_restore_guard') AS name").fetchone()["name"]:
        name = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        return not name.startswith("reader_restore_")
    row = conn.execute("SELECT state FROM privacy_restore_guard WHERE singleton").fetchone()
    if not row:
        name = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        return not name.startswith("reader_restore_")
    return row["state"] == "reconciled"


def lock_owner(conn, owner: UUID) -> None:
    if conn.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (owner,)).fetchone() is None:
        raise Problem("profile_unavailable")


def consume_request(conn, owner: UUID, kind: str, limit: int) -> None:
    row = conn.execute(
        """INSERT INTO request_budgets VALUES (%s, %s, now(), 1)
           ON CONFLICT (owner_id, kind) DO UPDATE SET
               used = CASE WHEN request_budgets.window_start <= now() - interval '1 minute'
                           THEN 1 ELSE request_budgets.used + 1 END,
               window_start = CASE WHEN request_budgets.window_start <= now() - interval '1 minute'
                                   THEN now() ELSE request_budgets.window_start END
           RETURNING used""",
        (owner, kind),
    ).fetchone()
    if row["used"] > limit:
        raise Problem("local_limit")
