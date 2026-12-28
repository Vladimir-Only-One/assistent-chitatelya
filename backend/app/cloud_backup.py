"""Explicit cloud backup export. Restore remains a separate, isolated operation."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from . import cloud_storage
from .config import Settings
from .db import Database
from .local_errors import OperationError
from .local_operations import checked_path, create_backup, digest, private_directory, utility_environment
from .privacy_journal import checkpoint, journal


class CloudTransport:
    def __init__(self, allow_private_without_tls=False):
        self.allow_private_without_tls = allow_private_without_tls

    def validate(self, dsn):
        params = conninfo_to_dict(dsn)
        allowed = {"host", "port", "dbname", "user", "password", "sslmode", "sslrootcert", "connect_timeout"}
        if (set(params) - allowed or not all(params.get(k) for k in ("host", "port", "dbname", "user"))
                or "," in params["host"] or "/" in params["host"]):
            raise OperationError("Use an explicit single PostgreSQL host and database.")
        mode = params.get("sslmode", "require")
        if mode not in ("require", "verify-ca", "verify-full"):
            if not (mode == "disable" and self.allow_private_without_tls):
                raise OperationError("TLS is required unless a private-network exception is explicitly approved.")
        params["sslmode"] = mode
        params["connect_timeout"] = "5"
        return params

    def connect(self, dsn):
        return psycopg.connect(make_conninfo(**self.validate(dsn)))

    def dump(self, binary, args, dsn):
        params = self.validate(dsn)
        names = {"host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE", "user": "PGUSER",
                 "password": "PGPASSWORD", "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT",
                 "connect_timeout": "PGCONNECT_TIMEOUT"}
        env = utility_environment()
        env.update({names[k]: str(v) for k, v in params.items()})
        executable = Path(binary) / ("pg_dump.exe" if os.name == "nt" else "pg_dump")
        if not executable.is_file():
            raise OperationError("Missing pg_dump.")
        try:
            result = subprocess.run([str(executable), *map(str, args)], capture_output=True, env=env, check=False)
        except OSError:
            raise OperationError("Could not run pg_dump.") from None
        if result.returncode:
            raise OperationError("pg_dump failed; no details logged.")


def export_journal(settings, db, destination):
    root, _, directory = cloud_storage.paths(settings)
    if not destination.is_absolute():
        raise OperationError("Journal export requires an absolute destination.")
    destination = checked_path(destination)
    if (destination == root or root in destination.parents or destination.exists()
            or not destination.parent.is_dir()):
        raise OperationError("Use a new protected destination outside the application volume.")
    with db.connect() as conn:
        baseline = checkpoint(conn, directory)
        with journal(directory, baseline["installation"], baseline["source_database"]) as (source, _):
            private_directory(destination)
            marker = destination / "INCOMPLETE"
            marker.write_text("Journal export incomplete. Do not restore.\n", encoding="utf-8")
            target = sqlite3.connect(destination / "deletions.sqlite3")
            try:
                source.backup(target)
            finally:
                target.close()
            manifest = {"checkpoint": baseline, "sha256": digest(destination / "deletions.sqlite3")}
            (destination / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            marker.unlink()
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Export a protected cloud backup to an operator-provided directory")
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--journal-destination", type=Path)
    parser.add_argument("--confirm-cloud-backup", action="store_true")
    parser.add_argument("--allow-private-network-without-tls", action="store_true")
    args = parser.parse_args()
    try:
        settings = Settings()
        if not args.confirm_cloud_backup or settings.access_mode != "cloud":
            raise OperationError("Explicit cloud backup confirmation is required.")
        root, books, journal = cloud_storage.paths(settings)
        cloud_storage.check(settings, Database(settings, runtime=True))
        destination = checked_path(args.destination)
        if not args.destination.is_absolute() or destination == root or root in destination.parents:
            raise OperationError("Use an absolute destination outside the application storage volume.")
        if args.journal_destination:
            journal_destination = checked_path(args.journal_destination)
            if (not args.journal_destination.is_absolute() or journal_destination == destination
                    or destination in journal_destination.parents or journal_destination in destination.parents
                    or journal_destination == root or root in journal_destination.parents):
                raise OperationError("Journal export must be separate from the data backup and application volume.")
        transport = CloudTransport(args.allow_private_network_without_tls)
        create_backup(settings.database_url.get_secret_value(), books, args.postgres_bin, destination,
                      transport=transport, journal_path=journal)
        if args.journal_destination:
            export_journal(settings, Database(settings, runtime=True), args.journal_destination)
        print("Cloud backup created. Store it separately from the live deletion journal.")
    except Exception:
        print("Cloud backup failed. Inspect the protected destination and configuration offline.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
