import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
import time
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo, conninfo_to_dict
import pytest

from app.config import Settings
from app.db import Database, SCHEMA_VERSION, migrate
from app import local_operations as ops


@pytest.mark.parametrize("origin", [None, "http://127.0.0.1:8099"])
def test_diagnose_api_respects_host_and_stopped_state(tmp_path, monkeypatch, origin):
    import uvicorn
    from app.main import create_app

    monkeypatch.setattr(ops, "ROOT", tmp_path)
    if origin is None:
        monkeypatch.delenv("APP_ORIGIN", raising=False)
    else:
        monkeypatch.setenv("APP_ORIGIN", origin)
    expected = origin or "http://127.0.0.1:8080"
    def no_database(*args, **kwargs):
        raise psycopg.OperationalError("Test database is unavailable")
    monkeypatch.setattr(ops, "connect_local", no_database)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    monkeypatch.setattr(ops, "API_PORT", sock.getsockname()[1])
    app = create_app(Settings(app_origin=expected, ai_external_enabled=False,
                              chat_provider="fixture", interview_provider="fixture"))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="critical"))
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        assert ops.diagnose("unused", tmp_path)["api"] is True
        # A mismatched Host must still be rejected by the existing middleware.
        monkeypatch.setenv("APP_ORIGIN", "http://127.0.0.1:9999")
        assert ops.diagnose("unused", tmp_path)["api"] is False
        if origin is None:
            monkeypatch.delenv("APP_ORIGIN")
        else:
            monkeypatch.setenv("APP_ORIGIN", origin)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert not thread.is_alive()
    assert ops.diagnose("unused", tmp_path)["api"] is False


def test_diagnose_rejects_non_loopback_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ORIGIN", "http://example.com:8080")
    def forbidden(*args, **kwargs):
        pytest.fail("No network connection should be attempted")
    monkeypatch.setattr(ops.http.client, "HTTPConnection", forbidden)
    assert ops.api_available() is False


@pytest.fixture(scope="module")
def isolated_source(tmp_path_factory):
    base = os.getenv("TEST_DATABASE_URL")
    if not base:
        pytest.skip("Set TEST_DATABASE_URL to a separate local test database.")
    if not conninfo_to_dict(base).get("dbname", "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must end in _test.", pytrace=False)
    ops.local_connection(base)
    binary = Path(os.getenv("TEST_POSTGRES_BIN") or ops.ROOT / ".local/postgres/pgsql/bin")
    name = "reader_ops_test_" + uuid4().hex
    admin = make_conninfo(base, dbname="postgres")
    source = make_conninfo(base, dbname=name)
    with ops.connect_local(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    try:
        migrate(Database(Settings(database_url=source)))
        storage = tmp_path_factory.mktemp("ops-source")
        key = str(uuid4())
        content = b"Fictional test book for local backup."
        (storage / key).write_bytes(content)
        with ops.connect_local(source) as conn:
            owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()[0]
            conn.execute("""INSERT INTO books (id,owner_id,title,author,format,original_name,size_bytes,
                sha256,storage_key,status) VALUES (%s,%s,'Test book','Fictional author','txt','test.txt',
                %s,%s,%s,'ready')""", (uuid4(), owner, len(content), hashlib.sha256(content).hexdigest(), key))
        yield source, storage, binary, admin
    finally:
        # Only the unique database created above is removed.
        with ops.connect_local(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def snapshot(isolated_source, tmp_path):
    source, storage, binary, _ = isolated_source
    destination = tmp_path / "snapshot"
    manifest = ops.create_backup(source, storage, binary, destination)
    return destination, manifest


def test_backup_restore_and_existing_target_protection(isolated_source, snapshot, tmp_path):
    source, storage, binary, admin = isolated_source
    backup, manifest = snapshot
    assert ops.verify_backup(backup, binary) == manifest
    target = "reader_restore_" + uuid4().hex
    restored = tmp_path / "restored"
    try:
        assert ops.restore_isolated(source, backup, binary, target, restored, storage) == manifest["counts"]
        assert not (restored / "INCOMPLETE").exists()
        assert len(list((restored / "books").iterdir())) == 1
        with pytest.raises(ops.OperationError, match="already exists"):
            ops.restore_isolated(source, backup, binary, target, tmp_path / "second", storage)
        with pytest.raises(ops.OperationError, match="new reader_restore_"):
            ops.restore_isolated(source, backup, binary, conninfo_to_dict(source)["dbname"],
                                 tmp_path / "forbidden", storage)
        with pytest.raises(ops.OperationError, match="new directory"):
            ops.restore_isolated(source, backup, binary, "reader_restore_unused", restored, storage)
    finally:
        with ops.connect_local(admin, autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target,)).fetchone():
                conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(target)))
    with ops.connect_local(source) as conn:
        assert ops.schema_and_counts(conn)[1] == manifest["counts"]


@pytest.mark.parametrize("damage", ["manifest", "hash", "missing", "extra", "traversal"])
def test_reject_damaged_snapshot(snapshot, isolated_source, damage):
    backup, _ = snapshot
    binary = isolated_source[2]
    manifest_path = backup / "manifest.json"
    if damage == "manifest":
        manifest_path.write_text("{", encoding="utf-8")
    elif damage == "hash":
        (backup / "database.dump").write_bytes(b"corrupt")
    elif damage == "missing":
        next((backup / "books").iterdir()).unlink()
    elif damage == "extra":
        (backup / "unexpected.txt").write_text("extra", encoding="utf-8")
    else:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["files"]["../escape"] = "0" * 64
        manifest_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ops.OperationError):
        ops.verify_backup(backup, binary)


def test_occupied_path_and_failed_backup_preserve_source(isolated_source, tmp_path, monkeypatch):
    source, storage, binary, _ = isolated_source
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    sentinel = occupied / "keep.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    with pytest.raises(FileExistsError):
        ops.create_backup(source, storage, binary, occupied)
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    before = {p.name: ops.digest(p) for p in storage.iterdir()}
    def fail(*args, **kwargs):
        raise ops.OperationError("Simulated failure.")
    monkeypatch.setattr(ops, "pg_tool", fail)
    incomplete = tmp_path / "failed"
    with pytest.raises(ops.OperationError):
        ops.create_backup(source, storage, binary, incomplete)
    assert (incomplete / "INCOMPLETE").exists()
    assert before == {p.name: ops.digest(p) for p in storage.iterdir()}
    with ops.connect_local(source) as conn:
        assert ops.schema_and_counts(conn)[1]["books"] == 1


def test_reject_links_and_external_connections(tmp_path):
    for dsn in ("host=example.com dbname=x", "host=127.0.0.1 hostaddr=192.0.2.1 dbname=x"):
        with pytest.raises(ops.OperationError):
            ops.local_connection(dsn)
    with pytest.raises(ops.OperationError):
        ops.outside_project(ops.ROOT / ".local" / "backup")
    source = tmp_path / "source"
    source.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation requires Windows developer mode or privileges.")
    with pytest.raises(ops.OperationError):
        ops.checked_path(link / "child")


def test_runtime_does_not_stop_foreign_process():
    shell = shutil.which("pwsh")
    if not shell:
        pytest.skip("PowerShell 7.4+ is required.")
    script = r"""
        $ErrorActionPreference = 'Stop'
        . ./scripts/local-runtime.ps1
        function Save-LocalRuntime($State) {}
        $state = @{ processes = @{ worker = @{ pid = $PID; started = '0' } } }
        Stop-ManagedProcess 'worker' $state
        if (-not (Get-Process -Id $PID)) { exit 1 }
        if ($state.processes.ContainsKey('worker')) { exit 2 }
    """
    result = subprocess.run([shell, "-NoProfile", "-Command", script], cwd=ops.ROOT,
                            capture_output=True, timeout=20)
    assert result.returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_powershell_backup_verify_restore(isolated_source, tmp_path):
    source, storage, binary, admin = isolated_source
    shell = shutil.which("pwsh")
    if not shell:
        pytest.skip("PowerShell 7.4+ is required.")
    env = os.environ.copy()
    env.update(DATABASE_URL=source, BOOK_STORAGE_DIR=str(storage), POSTGRES_BIN=str(binary),
               AI_EXTERNAL_ENABLED="false", OPENAI_API_KEY="")
    def run(*args):
        result = subprocess.run([shell, "-NoProfile", "-File", str(ops.ROOT / "local-operations.ps1"),
                                 *map(str, args)], cwd=ops.ROOT, env=env, capture_output=True, timeout=60)
        assert result.returncode == 0, "PowerShell operation failed"
        return result.stdout
    target = "reader_restore_" + uuid4().hex
    backup = tmp_path / "snapshot with spaces"
    restored = tmp_path / "restored with spaces"
    try:
        run("-Action", "Backup", "-Destination", backup)
        run("-Action", "Verify", "-Backup", backup)
        run("-Action", "Restore", "-Backup", backup, "-TargetDatabase", target, "-TargetStorage", restored)
        assert (restored / "books").is_dir()
        assert not (restored / "INCOMPLETE").exists()
    finally:
        with ops.connect_local(admin, autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target,)).fetchone():
                conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(target)))


def test_previous_schema_backup_restores_and_migrates(isolated_source, tmp_path, monkeypatch):
    source, storage, binary, admin = isolated_source
    clone = "reader_ops_test_" + uuid4().hex
    target = "reader_restore_" + uuid4().hex
    clone_dsn = make_conninfo(source, dbname=clone)
    with ops.connect_local(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(clone), sql.Identifier(conninfo_to_dict(source)["dbname"])))
    try:
        with ops.connect_local(clone_dsn) as conn:
            conn.execute("DROP TABLE cloud_sessions, cloud_login_limits")
            conn.execute("DROP TABLE full_reading_discussion_turns, full_reading_steps, full_reading_sections, "
                         "full_reading_items, full_reading_plans CASCADE")
            conn.execute("DROP FUNCTION full_reading_delete_source(), full_reading_delete_derived(), "
                         "full_reading_delete_for_essay(), privacy_full_reading_delete() CASCADE")
            conn.execute("ALTER TABLE ai_usage DROP COLUMN scope_digest, DROP COLUMN scope_book_id, "
                         "DROP COLUMN scope_step, DROP COLUMN estimated_usage_usd")
            conn.execute("ALTER TABLE reading_essays DROP CONSTRAINT reading_history_fields")
            conn.execute("""ALTER TABLE reading_essays ADD CONSTRAINT reading_history_fields CHECK (
                (historical_at IS NULL AND history_complete IS NULL AND source_essay_id IS NULL) OR
                (historical_at IS NOT NULL AND history_complete IS NOT NULL))""")
            conn.execute("DROP FUNCTION privacy_capture_delete() CASCADE")
            conn.execute("DROP TABLE privacy_restore_guard, privacy_journal_commits, "
                         "privacy_delete_outbox, privacy_installation")
            conn.execute("DROP TABLE real_reading_preview_items, real_reading_preview_sections, real_reading_previews")
            conn.execute("DROP FUNCTION real_preview_delete_for_item(), real_preview_delete_for_section(), "
                         "real_preview_redact_for_item(), real_preview_redact_for_book() CASCADE")
            conn.execute("ALTER TABLE book_sections DROP CONSTRAINT book_sections_owner_id_book_id_id_key")
            conn.execute("DROP TABLE essay_quality_reviews")
            conn.execute("DROP TABLE reading_consent_runs, reading_consent_books")
            conn.execute("DROP FUNCTION reading_consent_delete_essay()")
            conn.execute("DROP TABLE reading_privacy_preview_sources, reading_privacy_previews, "
                         "reading_privacy_sources, reading_privacy_demos")
            conn.execute("DELETE FROM schema_migrations WHERE version >= 19")
        with monkeypatch.context() as patch:
            patch.setattr(ops, "SCHEMA_VERSION", 18)
            manifest = ops.create_backup(clone_dsn, storage, binary, tmp_path / "legacy")
        assert manifest["schema_version"] == 18
        assert ops.verify_backup(tmp_path / "legacy", binary)["schema_version"] == 18
        assert ops.restore_isolated(clone_dsn, tmp_path / "legacy", binary, target,
                                    tmp_path / "restored", storage) == manifest["counts"]
        with ops.connect_local(make_conninfo(source, dbname=target)) as conn:
            assert ops.schema_and_counts(conn)[0] == SCHEMA_VERSION
    finally:
        with ops.connect_local(admin, autocommit=True) as conn:
            for name in (target, clone):
                if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                    conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
