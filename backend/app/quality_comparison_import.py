"""Import the explicitly supplied local 11.2 pilot. Never contacts a provider."""

import argparse
from pathlib import Path

import psycopg

from .config import Settings
from .db import Database
from .errors import Problem
from .quality_comparison import import_pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    try:
        db = Database(Settings())
        with db.connect() as conn:
            owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()
        if not owner:
            raise Problem("profile_unavailable")
        identity, created = import_pair(db, owner["id"], args.source)
        print(f"{'Imported' if created else 'Already imported'}: {identity}")
    except Problem as error:
        parser.exit(1, f"Import rejected: {error.code}\n")
    except (psycopg.Error, OSError, ValueError):
        parser.exit(1, "Import failed. Check local files and database availability.\n")
    except Exception:
        parser.exit(1, "Import failed. Check the local pilot files.\n")


if __name__ == "__main__":
    main()
