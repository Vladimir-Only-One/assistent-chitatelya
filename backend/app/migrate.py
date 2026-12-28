import re
import sys

from .config import Settings
from .db import Database, migrate


def failure_category(exc: Exception) -> str:
    # Never emit exception text, connection strings or SQL.
    code = getattr(exc, "sqlstate", None)
    if isinstance(code, str) and re.fullmatch(r"[A-Z0-9]{5}", code):
        return "sqlstate=" + code
    message = str(exc).lower()
    if "password authentication failed" in message:
        return "authentication_failed"
    if "database" in message and "does not exist" in message:
        return "database_not_found"
    if any(part in message for part in ("could not translate host name", "name or service not known", "getaddrinfo failed")):
        return "hostname_resolution_failed"
    if "connection refused" in message:
        return "connection_refused"
    if "timeout" in message or "timed out" in message:
        return "connection_timeout"
    if "no pg_hba" in message:
        return "connection_not_allowed"
    return "unclassified"


def main() -> None:
    phase = "configuration"
    try:
        db = Database(Settings())
        phase = "connection"
        with db.connect():
            pass
        phase = "migration"
        migrate(db)
    except Exception as exc:
        sys.exit(f"Migration failed: phase={phase}, category={failure_category(exc)}. No credentials logged.")
    print("Database migrations applied.")


if __name__ == "__main__":
    main()
