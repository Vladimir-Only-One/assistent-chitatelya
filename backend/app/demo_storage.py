"""Provision a separate, empty public demo schema and volume directory once."""
import sys

import psycopg

from .cloud_storage import initialize_new
from .config import Settings
from .db import Database, DEMO_SCHEMA, migrate
from .local_operations import checked_path


def prepare(settings):
    if not settings.public_demo_enabled:
        raise ValueError("Public demo is not enabled")
    root = checked_path(settings.cloud_storage_root)
    with psycopg.connect(settings.database_url.get_secret_value(), connect_timeout=3) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(15030002)")
        exists = conn.execute("SELECT 1 FROM pg_namespace WHERE nspname=%s", (DEMO_SCHEMA,)).fetchone()
        if exists:
            return
        # Never reuse an existing directory or initialize over an existing installation.
        root.mkdir(mode=0o700, exist_ok=False)
        from psycopg import sql
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(DEMO_SCHEMA)))
    db = Database(settings)
    migrate(db)
    initialize_new(settings, db)


if __name__ == "__main__":
    try:
        prepare(Settings())
    except Exception:
        sys.exit("Public demo storage preparation failed. Check isolated schema and storage.")
