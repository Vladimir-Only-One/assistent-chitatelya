import sys

from .config import Settings
from .db import Database, migrate


def main() -> None:
    try:
        migrate(Database(Settings()))
    except Exception:
        sys.exit("Migration failed. Check DATABASE_URL, database availability and migration version.")
    print("Database migrations applied.")


if __name__ == "__main__":
    main()
