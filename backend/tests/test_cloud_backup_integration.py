import os
import hashlib
from pathlib import Path
import re
from uuid import uuid4

import pytest
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import books, cloud_storage
from app.cloud_backup import CloudTransport, export_journal
from app.config import Settings
from app.db import Database, migrate
from app.local_operations import create_backup, restore_isolated, verify_backup
from app.passwords import hash_password
from app.privacy_reconciliation import reconcile


def test_cloud_backup_on_explicit_isolated_database(tmp_path, monkeypatch):
    dsn = os.environ.get("CLOUD_BACKUP_TEST_DSN")
    if not dsn:
        pytest.skip("Explicit isolated cloud backup test database required.")
    params = conninfo_to_dict(dsn)
    if params.get("host") != "127.0.0.1" or not re.fullmatch(r"reader_cloudfix_[a-f0-9]+_test", params.get("dbname", "")):
        pytest.fail("Unsafe cloud backup test target.")
    binary = Path(os.environ["TEST_POSTGRES_BIN"])
    root = tmp_path / "volume"
    root.mkdir()
    settings = Settings(database_url=dsn, access_mode="cloud", app_origin="https://reader.example",
        cloud_password_hash=hash_password("synthetic cloud password"), cloud_storage_root=root,
        book_storage_dir=root / "books", privacy_journal_dir=root / "privacy-journal")
    db = Database(settings)
    migrate(db)
    cloud_storage.initialize_new(settings, db)
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
    book, key = uuid4(), uuid4()
    content = b"Fictional cloud backup test."
    (root / "books" / str(key)).write_bytes(content)
    with db.connect() as conn:
        conn.execute("""INSERT INTO books (id,owner_id,title,author,format,original_name,size_bytes,
            sha256,storage_key,status) VALUES (%s,%s,'Fiction','Author','txt','test.txt',%s,%s,%s,'ready')""",
            (book, owner, len(content), hashlib.sha256(content).hexdigest(), key))
    destination = tmp_path / "backup"
    test_dsn = make_conninfo(dsn, sslmode="disable")
    manifest = create_backup(test_dsn, root / "books", binary, destination,
                             transport=CloudTransport(True), journal_path=root / "privacy-journal")
    assert manifest["privacy_checkpoint"]["source_database"] == params["dbname"]
    assert verify_backup(destination, binary) == manifest
    journal_manifest = export_journal(settings, db, tmp_path / "journal-export")
    assert journal_manifest["checkpoint"]["journal_id"] == manifest["privacy_checkpoint"]["journal_id"]
    assert cloud_storage.check(settings, db)["journal"] == "ready"
    books.remove(db, owner, book)
    monkeypatch.setenv("PRIVACY_JOURNAL_DIR", str(root / "privacy-journal"))
    target = "reader_restore_" + uuid4().hex
    restored = tmp_path / "restored"
    separate_admin = os.environ.get("CLOUD_RESTORE_TEST_ADMIN_DSN")
    admin = separate_admin or make_conninfo(dsn, dbname="postgres")
    if separate_admin:
        target_params = conninfo_to_dict(separate_admin)
        assert target_params.get("host") == "127.0.0.1" and target_params.get("dbname") == "postgres"
        assert target_params.get("port") != params.get("port") and target_params.get("user") == "reader"
        with psycopg.connect(admin) as dst, psycopg.connect(dsn) as src:
            assert dst.execute("SELECT system_identifier FROM pg_control_system()").fetchone() != \
                src.execute("SELECT system_identifier FROM pg_control_system()").fetchone()
    try:
        restore_isolated(dsn, destination, binary, target, restored, root / "books", target_admin_dsn=separate_admin)
        plan = reconcile(dsn, root / "books", binary, destination, target, restored, owner,
                         target_admin_dsn=separate_admin)
        assert plan["present"]["book"] == 1
        applied = reconcile(dsn, root / "books", binary, destination, target, restored, owner,
                            apply=True, confirm_target=target, target_admin_dsn=separate_admin)
        assert applied["status"] == "applied_to_isolated_target"
        assert reconcile(dsn, root / "books", binary, destination, target, restored, owner,
                         target_admin_dsn=separate_admin)["present"]["book"] == 0
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target,)).fetchone():
                conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(target)))
