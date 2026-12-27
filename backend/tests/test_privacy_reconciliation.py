import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest

from app import local_operations as ops, privacy_journal as journal
from app.config import Settings
from app.db import Database, migrate, runtime_target_allowed
from app.privacy_reconciliation import reconcile


@pytest.fixture
def scenario(tmp_path):
    base = os.getenv("TEST_DATABASE_URL")
    if not base:
        pytest.skip("Set TEST_DATABASE_URL to an isolated local test database.")
    if not conninfo_to_dict(base).get("dbname", "").endswith("_test"):
        pytest.fail("Only a separate test database is permitted.")
    ops.local_connection(base)
    binary = Path(os.environ["TEST_POSTGRES_BIN"])
    admin = make_conninfo(base, dbname="postgres")
    name = "reader_132_test_" + uuid4().hex
    target = "reader_restore_" + uuid4().hex
    source = make_conninfo(base, dbname=name)
    storage = tmp_path / "source" / "books"
    storage.mkdir(parents=True)
    db = Database(Settings(database_url=source, book_storage_dir=storage, ai_external_enabled=False))
    with ops.connect_local(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    try:
        migrate(db)
        with db.connect() as conn:
            owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
            books, sections, keys = [], [], []
            for i in range(3):
                book, section, key = uuid4(), uuid4(), uuid4()
                content = f"Fictional book {i}, private test content.".encode()
                (storage / str(key)).write_bytes(content)
                conn.execute("""INSERT INTO books (id,owner_id,title,author,format,original_name,size_bytes,
                    sha256,storage_key,status) VALUES (%s,%s,'Fiction','Author','txt','test.txt',%s,%s,%s,'ready')""",
                             (book, owner, len(content), hashlib.sha256(content).hexdigest(), key))
                conn.execute("""INSERT INTO book_sections (id,owner_id,book_id,position,content)
                    VALUES (%s,%s,%s,0,'Fictional section')""", (section, owner, book))
                books.append(book)
                sections.append(section)
                keys.append(key)
            item = uuid4()
            conn.execute("""INSERT INTO portrait_items (id,owner_id,kind,content,origin,actuality)
                VALUES (%s,%s,'belief','Fictional belief','direct_statement','current')""", (item, owner))
            previews = []
            for i in range(3):
                p = uuid4()
                conn.execute("""INSERT INTO real_reading_previews
                    (owner_id,id,book_id,selection,payload,digest,expires_at,state)
                    VALUES (%s,%s,%s,'{}',%s::jsonb,'test',now()+interval '1 hour','prepared')""",
                             (owner, p, books[2], json.dumps({"messages": [{"text": "Fictional secret"}],
                                                              "policy_version": "test", "price_version": "test"})))
                previews.append(p)
            conn.execute("INSERT INTO real_reading_preview_items VALUES (%s,%s,%s)", (owner, previews[1], item))
            conn.execute("UPDATE real_reading_previews SET expires_at=now()-interval '1 minute' WHERE id=%s",
                         (previews[2],))
        backup = tmp_path / "backup"
        manifest = ops.create_backup(source, storage, binary, backup)
        yield locals()
    finally:
        with ops.connect_local(admin, autocommit=True) as conn:
            for database in (target, name):
                if conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,)).fetchone():
                    conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


def restore(s, tmp_path):
    target_storage = tmp_path / "restored"
    ops.restore_isolated(s["source"], s["backup"], s["binary"], s["target"], target_storage, s["storage"])
    return target_storage


def run(s, storage, **kwargs):
    return reconcile(s["source"], s["storage"], s["binary"], s["backup"], s["target"], storage, s["owner"], **kwargs)


def test_full_reading_deletions_replayed(scenario, tmp_path):
    from app import full_discussion as discussion, full_reading as full, jobs, reading
    s = scenario
    db, owner, book = s["db"], s["owner"], s["books"][2]
    plan = full.prepare(db, owner, book, full.PlanRequest(goal="Fictional section"))
    launched = full.launch(db, owner, plan["id"], full.Launch(
        digest=plan["digest"], request_key=uuid4(), confirmed=True))
    full.process(db, jobs.claim_job(db))
    essay = launched["essay_id"]
    turn = discussion.prepare(db, owner, book, discussion.Preview(
        essay_id=essay, paragraph=0, question="Fictional objection"))
    discussion.send(db, owner, book, turn["id"], discussion.Confirm(digest=turn["digest"], confirmed=True))
    s["backup"] = tmp_path / "full-backup"
    ops.create_backup(s["source"], s["storage"], s["binary"], s["backup"])
    discussion.remove_thread(db, owner, book, turn["thread_id"])
    reading.remove(db, owner, book, essay)
    restored = restore(s, tmp_path)
    plan_result = run(s, restored)
    assert plan_result["present"]["full_plan"] == 1
    assert plan_result["present"]["full_discussion"] == 1
    run(s, restored, apply=True, confirm_target=s["target"])
    assert all(n == 0 for n in run(s, restored)["present"].values())


def test_replay_isolated_deletions_expiry_and_repeat(scenario, tmp_path):
    s = scenario
    with s["db"].connect() as conn:
        conn.execute("DELETE FROM books WHERE owner_id=%s AND id=%s", (s["owner"], s["books"][0]))
        conn.execute("DELETE FROM book_sections WHERE owner_id=%s AND id=%s", (s["owner"], s["sections"][1]))
        conn.execute("DELETE FROM portrait_items WHERE owner_id=%s AND id=%s", (s["owner"], s["item"]))
        conn.execute("DELETE FROM real_reading_previews WHERE owner_id=%s AND id=%s", (s["owner"], s["previews"][0]))
    storage = restore(s, tmp_path)
    target_dsn = make_conninfo(s["source"], dbname=s["target"])
    from psycopg.rows import dict_row
    with ops.connect_local(target_dsn, row_factory=dict_row) as conn:
        assert not runtime_target_allowed(conn)
    import psycopg
    guarded = Database(Settings(database_url=target_dsn, book_storage_dir=storage / "books"), runtime=True)
    with pytest.raises(psycopg.OperationalError):
        guarded.connect()
    before = ops.digest(s["backup"] / "manifest.json")
    plan = run(s, storage)
    assert plan["status"] == "plan_only"
    assert plan["present"]["book"] == plan["present"]["portrait"] == 1
    assert plan["present"]["preview"] == 2  # Includes the portrait's cascaded preview.
    assert plan["expiry"]["expired_payloads"] == 1
    assert (storage / "books" / str(s["keys"][0])).exists()
    result = run(s, storage, apply=True, confirm_target=s["target"])
    assert result["status"] == "applied_to_isolated_target"
    assert not (storage / "books" / str(s["keys"][0])).exists()
    assert (storage / "books" / str(s["keys"][2])).exists()
    with ops.connect_local(target_dsn, row_factory=dict_row) as conn:
        assert runtime_target_allowed(conn)
        assert conn.execute("SELECT count(*) AS n FROM books").fetchone()["n"] == 2
        assert not conn.execute("SELECT 1 FROM portrait_items WHERE id=%s", (s["item"],)).fetchone()
        assert not conn.execute("SELECT 1 FROM real_reading_previews WHERE id=%s", (s["previews"][1],)).fetchone()
        assert not conn.execute("SELECT payload ? 'messages' AS text FROM real_reading_previews WHERE id=%s",
                                (s["previews"][2],)).fetchone()["text"]
    with guarded.connect() as conn:
        assert runtime_target_allowed(conn)
    assert run(s, storage, apply=True, confirm_target=s["target"])["status"] == "applied_to_isolated_target"
    assert ops.digest(s["backup"] / "manifest.json") == before
    assert ops.verify_backup(s["backup"], s["binary"]) == s["manifest"]
    assert (s["storage"] / str(s["keys"][0])).exists()  # Direct SQL did not touch source files.
    with journal.journal(journal_directory := ops.journal_directory(s["storage"]),
                         s["manifest"]["privacy_checkpoint"]["installation"], s["name"]) as (store, _):
        assert "Fictional" not in str(store.execute("SELECT payload FROM batches").fetchall())
    with ops.connect_local(s["source"]) as conn:
        assert conn.execute("SELECT count(*) FROM books").fetchone()[0] == 2
    with ops.connect_local(target_dsn) as conn:
        conn.execute("DELETE FROM privacy_restore_guard")
    with pytest.raises(psycopg.OperationalError):
        guarded.connect()


def test_target_owner_journal_and_legacy_fail_closed(scenario, tmp_path, monkeypatch):
    s = scenario
    storage = restore(s, tmp_path)
    with pytest.raises(ops.OperationError):
        run(s, storage, apply=True, confirm_target="wrong")
    with pytest.raises(ops.OperationError):
        reconcile(s["source"], s["storage"], s["binary"], s["backup"], s["target"], storage, uuid4())
    with pytest.raises(ops.OperationError):
        reconcile(s["source"], s["storage"], s["binary"], s["backup"], s["name"], storage, s["owner"])
    with pytest.raises(ops.OperationError):
        run(s, tmp_path / "not-a-restore")
    import app.privacy_reconciliation as module
    monkeypatch.setattr(module, "journal_directory", lambda _: tmp_path / "missing-journal")
    assert run(s, storage)["status"] == "manual_review_required"
    with pytest.raises(ops.OperationError):
        run(s, storage, apply=True, confirm_target=s["target"])
    legacy = tmp_path / "legacy"
    shutil.copytree(s["backup"], legacy)
    manifest = json.loads((legacy / "manifest.json").read_text())
    del manifest["privacy_checkpoint"]
    (legacy / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert reconcile(s["source"], s["storage"], s["binary"], legacy, s["target"], storage,
                     s["owner"])["status"] == "manual_review_required"


def test_interrupted_commit_and_rollback_are_resolved(scenario, tmp_path, monkeypatch):
    s = scenario
    monkeypatch.setattr(journal, "finish_commit", lambda *args: None)
    with s["db"].connect() as conn:
        conn.execute("DELETE FROM real_reading_previews WHERE id=%s", (s["previews"][0],))
    original = journal.prepare_commit
    def interrupted(conn, directory):
        batch = original(conn, directory)
        if batch:
            raise RuntimeError("Simulated interruption before commit")
        return batch
    monkeypatch.setattr(journal, "prepare_commit", interrupted)
    with pytest.raises(RuntimeError):
        with s["db"].connect() as conn:
            conn.execute("DELETE FROM portrait_items WHERE id=%s", (s["item"],))
    monkeypatch.setattr(journal, "prepare_commit", original)
    storage = restore(s, tmp_path)
    plan = run(s, storage)
    assert plan["present"]["preview"] == 1
    assert plan["present"]["portrait"] == 0
    run(s, storage, apply=True, confirm_target=s["target"])


def test_unexported_sql_blocks(scenario, tmp_path):
    s = scenario
    storage = restore(s, tmp_path)
    with ops.connect_local(s["source"]) as conn:
        conn.execute("DELETE FROM real_reading_previews WHERE id=%s", (s["previews"][0],))
    assert run(s, storage)["status"] == "manual_review_required"
    with pytest.raises(ops.OperationError):
        run(s, storage, apply=True, confirm_target=s["target"])


def test_foreign_owner_and_unavailable_journal_do_not_delete(scenario, tmp_path, monkeypatch):
    s = scenario
    storage = restore(s, tmp_path)
    with s["db"].connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('fictional-other') RETURNING id").fetchone()["id"]
        item = conn.execute("""INSERT INTO portrait_items (owner_id,kind,content,origin,actuality)
            VALUES (%s,'belief','Fictional other','direct_statement','current') RETURNING id""", (other,)).fetchone()["id"]
    with s["db"].connect() as conn:
        conn.execute("DELETE FROM portrait_items WHERE owner_id=%s AND id=%s", (other, item))
    with pytest.raises(ops.OperationError, match="another owner"):
        run(s, storage)
    from app.errors import Problem
    def unavailable(*args, **kwargs):
        raise ops.OperationError("Journal unavailable")
    monkeypatch.setattr(journal, "journal", unavailable)
    with pytest.raises(Problem, match="privacy_journal_unavailable"):
        with s["db"].connect() as conn:
            conn.execute("UPDATE books SET status='deleting' WHERE owner_id=%s AND id=%s",
                         (s["owner"], s["books"][0]))
    with ops.connect_local(s["source"]) as conn:
        assert conn.execute("SELECT status FROM books WHERE id=%s", (s["books"][0],)).fetchone()[0] == "ready"
    assert (s["storage"] / str(s["keys"][0])).exists()


def test_revocation_is_replayed_without_payload(scenario, tmp_path):
    s = scenario
    with s["db"].connect() as conn:
        conn.execute("UPDATE real_reading_previews SET state='revoked' WHERE id=%s", (s["previews"][0],))
    storage = restore(s, tmp_path)
    plan = run(s, storage)
    assert plan["present"]["preview_revoke"] == 1
    assert "Fictional secret" not in json.dumps(plan)
    run(s, storage, apply=True, confirm_target=s["target"])
    with ops.connect_local(make_conninfo(s["source"], dbname=s["target"])) as conn:
        state, payload = conn.execute("SELECT state,payload FROM real_reading_previews WHERE id=%s",
                                      (s["previews"][0],)).fetchone()
        assert state == "revoked" and "messages" not in payload


def test_powershell_plan_and_apply(scenario, tmp_path):
    s = scenario
    with s["db"].connect() as conn:
        conn.execute("DELETE FROM real_reading_previews WHERE id=%s", (s["previews"][0],))
    storage = restore(s, tmp_path)
    env = dict(os.environ, DATABASE_URL=s["source"], BOOK_STORAGE_DIR=str(s["storage"]),
               PRIVACY_JOURNAL_DIR=str(ops.journal_directory(s["storage"])),
               POSTGRES_BIN=str(s["binary"]), AI_EXTERNAL_ENABLED="false")
    script = ops.ROOT / "local-operations.ps1"
    common = ["-Backup", str(s["backup"]), "-TargetDatabase", s["target"],
              "-TargetStorage", str(storage), "-Owner", str(s["owner"])]
    for action, extra, status in (("ReconcilePlan", [], "plan_only"),
                                  ("ReconcileApply", ["-ConfirmTarget", s["target"]], "applied_to_isolated_target")):
        result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), "-Action", action, *common, *extra],
                                env=env, capture_output=True, text=True)
        assert result.returncode == 0
        assert json.loads(result.stdout)["status"] == status
