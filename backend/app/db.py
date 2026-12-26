from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .config import Settings
from .errors import Problem

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
SCHEMA_VERSION = 10


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings

    def connect(self):
        return psycopg.connect(
            self.settings.database_url.get_secret_value(), connect_timeout=3, row_factory=dict_row,
        )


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
    return versions == set(range(1, SCHEMA_VERSION + 1))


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
