"""Offline local backup and isolated restore. Never overwrites an existing database."""
import argparse
import csv
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from dotenv import dotenv_values

from .db import SCHEMA_VERSION
from .local_errors import OperationError

ROOT = Path(__file__).resolve().parents[2]
FORMAT = 1
API_PORT = 8000
COUNTS = ("users", "books", "portrait_items", "reading_essays", "jobs", "ai_usage")
COUNTS_24 = ("full_reading_plans", "full_reading_steps", "full_reading_discussion_turns")


def count_tables(version):
    return COUNTS + (COUNTS_24 if version >= 24 else ())
RESTORE_NAME = re.compile(r"reader_restore_[a-z0-9_]{1,48}\Z")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def checked_path(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if os.path.lexists(part):
            if is_link(part):
                raise OperationError("Links and reparse points are not allowed.")
    return path


def outside_project(path):
    path = checked_path(path)
    if path == ROOT or ROOT in path.parents:
        raise OperationError("Use a directory outside the Git workspace.")
    return path


def private_directory(path):
    path.mkdir(mode=0o700, parents=False, exist_ok=False)
    (path / "INCOMPLETE").write_text("Local operation incomplete. Do not use.\n", encoding="utf-8")
    if os.name == "nt":
        try:
            output = subprocess.check_output(
                ["whoami", "/user", "/fo", "csv", "/nh"], stderr=subprocess.DEVNULL, text=True
            )
            sid = next(csv.reader(output.splitlines()))[1]
            if not re.fullmatch(r"S-1-[0-9-]+", sid):
                raise ValueError()
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            raise OperationError("Could not restrict directory permissions; no data was written.") from None


def local_connection(dsn):
    params = conninfo_to_dict(dsn)
    host = params.get("host", "")
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if (not loopback or params.get("hostaddr") or not params.get("dbname")
            or not params.get("user") or not params.get("port")):
        raise OperationError("Only an explicit loopback PostgreSQL connection is permitted.")
    allowed = {"host", "port", "dbname", "user", "password", "connect_timeout", "options"}
    if set(params) - allowed or params.get("options"):
        raise OperationError("Unsupported PostgreSQL connection parameters.")
    return params


def connect_local(dsn, **kwargs):
    params = local_connection(dsn)
    # Pin the address even if a libpq environment variable specifies another host.
    address = "127.0.0.1" if params["host"] == "localhost" else params["host"]
    return psycopg.connect(make_conninfo(dsn, hostaddr=address, options=""), **kwargs)


def pg_environment(dsn):
    params = local_connection(dsn)
    names = {"host": "PGHOST", "port": "PGPORT", "dbname": "PGDATABASE",
             "user": "PGUSER", "password": "PGPASSWORD", "connect_timeout": "PGCONNECT_TIMEOUT"}
    # Do not let inherited libpq settings redirect the connection.
    env = utility_environment()
    env.update({names[k]: str(v) for k, v in params.items() if k in names})
    if "PGPASSWORD" not in env and os.environ.get("PGPASSWORD"):
        env["PGPASSWORD"] = os.environ["PGPASSWORD"]
    if env.get("PGHOST") == "localhost":
        env["PGHOST"] = "127.0.0.1"
    env["PGCONNECT_TIMEOUT"] = "5"
    return env


def utility_environment():
    # PostgreSQL utilities do not need application credentials or proxy settings.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT",
               "USERPROFILE", "APPDATA", "LANG", "LC_ALL"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def pg_tool(binary, name, args, dsn=None):
    executable = Path(binary) / (name + (".exe" if os.name == "nt" else ""))
    if not executable.is_file():
        raise OperationError(f"Missing PostgreSQL utility: {name}.")
    try:
        result = subprocess.run([str(executable), *map(str, args)], capture_output=True,
                                text=True, env=pg_environment(dsn) if dsn else utility_environment(), check=False)
    except OSError:
        raise OperationError(f"Could not run {name}.") from None
    if result.returncode:
        raise OperationError(f"{name} failed (exit {result.returncode}); no details logged.")
    return result.stdout


def schema_and_counts(conn, expected_version=None):
    expected_version = SCHEMA_VERSION if expected_version is None else expected_version
    versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    if versions != list(range(1, expected_version + 1)):
        raise OperationError("Unsupported database schema version.")
    counts = {}
    for table in count_tables(expected_version):
        counts[table] = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]
    return versions[-1], counts


def books(conn):
    rows = conn.execute("SELECT storage_key, sha256, size_bytes, status FROM books ORDER BY storage_key").fetchall()
    if any(row[3] in ("deleting", "delete_failed") for row in rows):
        raise OperationError("Resolve pending book deletion before taking a snapshot.")
    return [(str(UUID(str(key))), checksum, size) for key, checksum, size, _ in rows]


def server_major(conn, binary):
    major = int(conn.info.server_version) // 10000
    for tool in ("pg_dump", "pg_restore"):
        match = re.search(r"\b(\d+)\.\d+", pg_tool(binary, tool, ["--version"]))
        if not match or int(match.group(1)) != major:
            raise OperationError("Use pg_dump and pg_restore matching the server major version.")
    return major


def lock_tables(conn):
    # SHARE conflicts with writes and is compatible with pg_dump's ACCESS SHARE.
    conn.execute("SET LOCAL lock_timeout = '2s'")
    tables = conn.execute("""SELECT tablename FROM pg_tables
        WHERE schemaname = 'public' ORDER BY tablename""").fetchall()
    if not tables:
        raise OperationError("No application tables found.")
    names = sql.SQL(", ").join(sql.Identifier("public", row[0]) for row in tables)
    conn.execute(sql.SQL("LOCK TABLE {} IN SHARE MODE NOWAIT").format(names))


def journal_directory(storage):
    from .config import privacy_journal_path
    settings = dotenv_values(ROOT / ".env", interpolate=False) if (ROOT / ".env").is_file() else {}
    configured = os.environ.get("PRIVACY_JOURNAL_DIR") or settings.get("PRIVACY_JOURNAL_DIR")
    if configured:
        path = Path(configured)
        path = path if path.is_absolute() else ROOT / "backend" / path
        return privacy_journal_path(Path(storage), path)
    return privacy_journal_path(Path(storage))


def create_backup(dsn, storage, binary, destination, policy=None, *, transport=None, journal_path=None):
    if transport is None:
        local_connection(dsn)
    else:
        transport.validate(dsn)
    storage = checked_path(storage)
    destination = outside_project(destination) if transport is None else checked_path(destination)
    if not destination.parent.is_dir():
        raise OperationError("Create the backup parent directory first.")
    if destination == storage or storage in destination.parents:
        raise OperationError("Backup must be outside book storage.")
    journal_path = checked_path(journal_path or journal_directory(storage))
    if destination == journal_path or journal_path in destination.parents or destination in journal_path.parents:
        raise OperationError("Backup must be separate from the deletion journal.")
    private_directory(destination)
    marker = destination / "INCOMPLETE"
    marker.write_text("Backup incomplete. Do not restore.\n", encoding="utf-8")
    try:
        with (connect_local(dsn, connect_timeout=5) if transport is None else transport.connect(dsn)) as conn:
            major = server_major(conn, binary)
            versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
            lock_tables(conn)
            privacy = None
            if versions and versions[-1] >= 23:
                from .privacy_journal import checkpoint
                privacy = checkpoint(conn, journal_path)
            version, counts = schema_and_counts(conn)
            originals = books(conn)
            dump_args = ["--format=custom", "--no-owner", "--no-acl", "--no-password", "--lock-wait-timeout=5000",
                         "--file", destination / "database.dump"]
            if transport is None:
                pg_tool(binary, "pg_dump", dump_args, dsn)
            else:
                transport.dump(binary, dump_args, dsn)
            (destination / "books").mkdir()
            for key, checksum, size in originals:
                source = checked_path(storage / key)
                if not source.is_file() or source.stat().st_size != size or digest(source) != checksum:
                    raise OperationError("A book original is missing or does not match its database record.")
                shutil.copyfile(source, destination / "books" / key)
            if policy:
                from .ai_usage import Policy
                policy = checked_path(policy)
                raw = policy.read_bytes()
                if len(raw) > 1024 * 1024:
                    raise OperationError("Policy file is too large.")
                try:
                    Policy.model_validate_json(raw)
                except ValueError:
                    raise OperationError("Configured policy is not a valid policy file.") from None
                (destination / "ai-policy.json").write_bytes(raw)
            pg_tool(binary, "pg_restore", ["--list", destination / "database.dump"])
            files = {p.relative_to(destination).as_posix(): digest(p)
                     for p in [destination / "database.dump", *(destination / "books").iterdir(),
                               *([destination / "ai-policy.json"] if policy else [])]}
            manifest = {"format": FORMAT, "created_utc": datetime.now(timezone.utc).isoformat(),
                        "schema_version": version, "postgres_major": major, "counts": counts, "files": files,
                        "privacy_checkpoint": privacy}
            (destination / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        marker.unlink()
        return manifest
    except Exception:
        # Leave the incomplete directory intact for inspection. Never overwrite or delete it.
        raise


def verify_backup(directory, binary):
    directory = checked_path(directory)
    if not directory.is_dir() or (directory / "INCOMPLETE").exists():
        raise OperationError("Backup is absent or incomplete.")
    try:
        manifest_path = checked_path(directory / "manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (manifest["format"] != FORMAT or type(manifest["schema_version"]) is not int
                or not 18 <= manifest["schema_version"] <= SCHEMA_VERSION
                  or set(manifest["counts"]) != set(count_tables(manifest["schema_version"]))
                or not all(type(v) is int and v >= 0 for v in manifest["counts"].values())
                or type(manifest["postgres_major"]) is not int
                or datetime.fromisoformat(manifest["created_utc"]).utcoffset() != timezone.utc.utcoffset(None)):
            raise ValueError()
        files = manifest["files"]
        if (not isinstance(files, dict) or "database.dump" not in files or
                sum(name.startswith("books/") for name in files) != manifest["counts"]["books"]):
            raise ValueError()
        for name, checksum in files.items():
            if name not in ("database.dump", "ai-policy.json"):
                parts = PurePosixPath(name).parts
                if len(parts) != 2 or parts[0] != "books" or str(UUID(parts[1])) != parts[1] or name != "/".join(parts):
                    raise ValueError()
            if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
                raise ValueError()
        actual = set()
        for base, dirs, names in os.walk(directory, followlinks=False):
            for name in dirs + names:
                p = checked_path(Path(base) / name)
                if p.is_file():
                    actual.add(p.relative_to(directory).as_posix())
                elif not p.is_dir() or p.relative_to(directory).as_posix() != "books":
                    raise ValueError()
        if actual != set(files) | {"manifest.json"} or not (directory / "books").is_dir():
            raise ValueError()
        if any(digest(directory / name) != checksum for name, checksum in files.items()):
            raise OperationError("Backup checksum mismatch.")
        version = re.search(r"\b(\d+)\.\d+", pg_tool(binary, "pg_restore", ["--version"]))
        if not version or int(version.group(1)) != manifest["postgres_major"]:
            raise OperationError("Use pg_restore matching the backup PostgreSQL major version.")
        pg_tool(binary, "pg_restore", ["--list", directory / "database.dump"])
        return manifest
    except OperationError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise OperationError("Invalid manifest or backup composition.") from None


def restore_admin(dsn, target_admin_dsn=None):
    """Only explicit loopback connections may administer an isolated target."""
    local_connection(dsn)
    if target_admin_dsn is None:
        return make_conninfo(dsn, dbname="postgres")
    if local_connection(target_admin_dsn)["dbname"] != "postgres":
        raise OperationError("Target cluster connection must use the postgres database.")
    return target_admin_dsn


def restore_isolated(dsn, directory, binary, target_name, target_storage, source_storage=None, *, target_admin_dsn=None):
    params = local_connection(dsn)
    if not RESTORE_NAME.fullmatch(target_name) or target_name == params["dbname"]:
        raise OperationError("Restore requires a new reader_restore_ database name.")
    directory = checked_path(directory)
    manifest = verify_backup(directory, binary)
    target_storage = outside_project(target_storage)
    if (target_storage == directory or directory in target_storage.parents or
            (source_storage and (target_storage == checked_path(source_storage)
             or checked_path(source_storage) in target_storage.parents))):
        raise OperationError("Restore storage must be outside the backup and source storage.")
    if target_storage.exists() or not target_storage.parent.is_dir():
        raise OperationError("Restore storage must be a new directory with an existing parent.")
    admin = restore_admin(dsn, target_admin_dsn)
    with connect_local(admin, autocommit=True, connect_timeout=5) as conn:
        if server_major(conn, binary) != manifest["postgres_major"]:
            raise OperationError("Restore server version differs from the backup.")
        if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target_name,)).fetchone():
            raise OperationError("Target database already exists. Nothing was overwritten.")
        private_directory(target_storage)
        (target_storage / "INCOMPLETE").write_text("Restore incomplete.\n", encoding="utf-8")
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(target_name)))
    target_dsn = make_conninfo(admin, dbname=target_name)
    pg_tool(binary, "pg_restore", ["--exit-on-error", "--no-owner", "--no-acl", "--no-password",
            "--dbname", target_name, directory / "database.dump"], target_dsn)
    (target_storage / "books").mkdir()
    for name in manifest["files"]:
        if name.startswith("books/"):
            shutil.copyfile(directory / name, target_storage / name)
        elif name == "ai-policy.json":
            shutil.copyfile(directory / name, target_storage / name)
    with connect_local(target_dsn, connect_timeout=5) as conn:
        version, counts = schema_and_counts(conn, manifest["schema_version"])
        if version != manifest["schema_version"] or counts != manifest["counts"]:
            raise OperationError("Restored database counts do not match.")
        originals = books(conn)
        expected = {f"books/{key}" for key, _, _ in originals}
        if expected != {name for name in manifest["files"] if name.startswith("books/")}:
            raise OperationError("Restored book references do not match the archive.")
        for key, checksum, size in originals:
            path = target_storage / "books" / key
            if path.stat().st_size != size or digest(path) != checksum:
                raise OperationError("Restored book does not match its database record.")
        if conn.execute("""SELECT 1 FROM pg_constraint WHERE contype='f' AND NOT convalidated
                            AND connamespace = 'public'::regnamespace LIMIT 1""").fetchone():
            raise OperationError("Restored database has unvalidated foreign keys.")
    from .config import Settings
    from .db import Database, migrate
    from uuid import uuid4
    params = local_connection(target_dsn)
    pinned = make_conninfo(target_dsn, hostaddr="127.0.0.1" if params["host"] == "localhost" else params["host"],
                           options="")
    migrate(Database(Settings(database_url=pinned)))
    token = str(uuid4())
    backup_hash = digest(directory / "manifest.json")
    storage_hash = path_fingerprint(target_storage)
    with connect_local(target_dsn, connect_timeout=5) as conn:
        conn.execute("DELETE FROM privacy_restore_guard")
        conn.execute("""INSERT INTO privacy_restore_guard
            (singleton,token,backup_hash,source_database,storage_hash,state)
            VALUES (true,%s,%s,%s,%s,'isolated')""",
                     (token, backup_hash, local_connection(dsn)["dbname"], storage_hash))
    (target_storage / ".privacy-restore.json").write_text(json.dumps({"token": token}), encoding="utf-8")
    (target_storage / "INCOMPLETE").unlink()
    return counts


def path_fingerprint(path):
    return hashlib.sha256(os.path.normcase(str(checked_path(path))).encode()).hexdigest()


def runtime_config():
    settings = dotenv_values(ROOT / ".env", interpolate=False) if (ROOT / ".env").is_file() else {}
    def value(name):
        return os.environ.get(name) or settings.get(name)
    state_path = ROOT / ".local/runtime/processes.json"
    state = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.is_file() else {}
    dsn = os.environ.get("DATABASE_URL")
    if not dsn and all(k in state for k in ("databaseName", "databasePort", "databaseUser")):
        password = value("READER_POSTGRES_PASSWORD") or os.environ.get("PGPASSWORD")
        password_file = ROOT / ".local/runtime/postgres-password.txt"
        if not password and password_file.is_file():
            password = password_file.read_text(encoding="utf-8-sig").strip()
        dsn = make_conninfo(host="127.0.0.1", port=state["databasePort"],
                            dbname=state["databaseName"], user=state["databaseUser"],
                            **({"password": password} if password else {}))
    if not dsn:
        dsn = settings.get("DATABASE_URL")
    if not dsn:
        raise OperationError("Start the local runtime or set DATABASE_URL locally.")
    local_connection(dsn)
    def app_path(raw):
        path = Path(raw)
        return path if path.is_absolute() else ROOT / "backend" / path
    storage = app_path(value("BOOK_STORAGE_DIR")) if value("BOOK_STORAGE_DIR") else ROOT / ".local/books"
    policy = app_path(value("AI_POLICY_FILE")) if value("AI_POLICY_FILE") else None
    binary = value("POSTGRES_BIN") or state.get("postgresBin") or ROOT / ".local/postgres/pgsql/bin"
    return dsn, storage, policy, Path(binary)


def configured_api_host():
    origin = os.environ.get("APP_ORIGIN")
    if origin is None and (ROOT / ".env").is_file():
        origin = dotenv_values(ROOT / ".env", interpolate=False).get("APP_ORIGIN")
    if origin is None:
        origin = "http://127.0.0.1:8080"
    try:
        parsed = urlsplit(origin)
        if (not re.fullmatch(r"http://127\.0\.0\.1(?::[0-9]{1,5})?", origin)
                or parsed.port == 0):
            raise ValueError()
        return parsed.netloc
    except ValueError:
        raise OperationError("APP_ORIGIN must be an HTTP loopback origin.") from None


def api_available():
    try:
        host = configured_api_host()
        api = http.client.HTTPConnection("127.0.0.1", API_PORT, timeout=2)
        try:
            api.request("GET", "/api/health", headers={"Host": host})
            response = api.getresponse()
            return response.status == 200 and json.load(response).get("status") == "ok"
        finally:
            api.close()
    except (OSError, ValueError, AttributeError, OperationError, http.client.HTTPException):
        return False


def diagnose(dsn, storage):
    result = {"database": False, "schema": False, "worker": False,
              "storage_exists": False, "storage_writable": False, "free_bytes": None,
              "api": False, "queue": None}
    try:
        with connect_local(dsn, connect_timeout=3) as conn:
            result["database"] = True
            versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
            result["schema"] = versions == list(range(1, SCHEMA_VERSION + 1))
            if result["schema"]:
                result["worker"] = conn.execute("""SELECT EXISTS (SELECT 1 FROM worker_heartbeats
                    WHERE seen_at > clock_timestamp() - interval '30 seconds')""").fetchone()[0]
                result["queue"] = dict(conn.execute("SELECT status, count(*) FROM jobs GROUP BY status").fetchall())
    except psycopg.Error:
        pass
    try:
        path = checked_path(storage)
        result["storage_exists"] = path.is_dir()
        parent = path
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        result["storage_writable"] = parent.is_dir() and os.access(parent, os.W_OK)
        try:
            result["free_bytes"] = shutil.disk_usage(parent).free
        except OSError:
            # Windows may deny querying a directory even when the volume is readable.
            if parent.anchor:
                result["free_bytes"] = shutil.disk_usage(parent.anchor).free
    except (OSError, OperationError):
        pass
    result["api"] = api_available()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local operations. No external providers are called.")
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup")
    backup.add_argument("--destination", required=True, type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("--backup", required=True, type=Path)
    restore = commands.add_parser("restore")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--target-database", required=True)
    restore.add_argument("--target-storage", required=True, type=Path)
    restore.add_argument("--separate-local-cluster", action="store_true")
    commands.add_parser("diagnose")
    for action in ("reconcile-plan", "reconcile-apply"):
        command = commands.add_parser(action)
        command.add_argument("--backup", required=True, type=Path)
        command.add_argument("--target-database", required=True)
        command.add_argument("--target-storage", required=True, type=Path)
        command.add_argument("--owner", required=True, type=UUID)
        command.add_argument("--separate-local-cluster", action="store_true")
        if action == "reconcile-apply":
            command.add_argument("--confirm-target", required=True)
    args = parser.parse_args(argv)
    try:
        dsn, storage, policy, binary = runtime_config()
        target_admin = None
        if getattr(args, "separate_local_cluster", False):
            target_admin = os.environ.get("READER_RESTORE_ADMIN_DSN")
            if not target_admin:
                raise OperationError("Set the isolated target admin connection locally.")
            restore_admin(dsn, target_admin)
        if args.command == "backup":
            manifest = create_backup(dsn, storage, binary, args.destination, policy)
            print(json.dumps({"backup": "complete", "schema": manifest["schema_version"],
                              "counts": manifest["counts"]}))
        elif args.command == "verify":
            manifest = verify_backup(args.backup, binary)
            print(json.dumps({"backup": "verified", "schema": manifest["schema_version"],
                              "counts": manifest["counts"]}))
        elif args.command == "restore":
            counts = restore_isolated(dsn, args.backup, binary, args.target_database, args.target_storage, storage,
                                      target_admin_dsn=target_admin)
            print(json.dumps({"restore": "isolated", "counts": counts}))
        elif args.command.startswith("reconcile-"):
            from .privacy_reconciliation import reconcile
            result = reconcile(dsn, storage, binary, args.backup, args.target_database, args.target_storage,
                               args.owner, apply=args.command == "reconcile-apply",
                               confirm_target=getattr(args, "confirm_target", None), target_admin_dsn=target_admin)
            print(json.dumps(result, indent=2))
        else:
            print(json.dumps(diagnose(dsn, storage), indent=2))
    except OperationError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, psycopg.Error, subprocess.SubprocessError):
        print("Local operation failed. Check paths, permissions, database and PostgreSQL utilities. "
              "Incomplete copies are retained.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
