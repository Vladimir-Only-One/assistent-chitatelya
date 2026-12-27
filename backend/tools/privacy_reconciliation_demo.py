"""Prepare and inspect a disposable, synthetic 13.2 scenario on a test cluster."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import books, local_operations as ops, portrait
from app.config import Settings
from app.db import Database, migrate
from app.privacy_reconciliation import reconcile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "plan", "apply"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--confirm-target")
    args = parser.parse_args()
    base = os.environ.get("TEST_DATABASE_URL", "")
    if not base or not conninfo_to_dict(base).get("dbname", "").endswith("_test"):
        raise ops.OperationError("Set TEST_DATABASE_URL to a separate local test database.")
    ops.local_connection(base)
    binary = Path(os.environ["TEST_POSTGRES_BIN"])
    root = ops.outside_project(args.root)
    os.environ["PRIVACY_JOURNAL_DIR"] = str(root / "source" / "privacy-journal")
    if args.action == "prepare":
        if root.exists() or not root.parent.is_dir():
            raise ops.OperationError("Use a new directory with an existing parent.")
        ops.private_directory(root)
        name, target = "reader_132_demo_" + uuid4().hex, "reader_restore_" + uuid4().hex
        source = make_conninfo(base, dbname=name)
        admin = make_conninfo(base, dbname="postgres")
        with ops.connect_local(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        storage = root / "source" / "books"
        storage.mkdir(parents=True)
        db = Database(Settings(database_url=source, book_storage_dir=storage, ai_external_enabled=False,
                               privacy_journal_dir=root / "source" / "privacy-journal"))
        migrate(db)
        with db.connect() as conn:
            owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
            book_ids = []
            for i in range(2):
                book, key = uuid4(), uuid4()
                content = f"Fictional demonstration book {i}.".encode()
                (storage / str(key)).write_bytes(content)
                conn.execute("""INSERT INTO books (id,owner_id,title,author,format,original_name,size_bytes,
                    sha256,storage_key,status) VALUES (%s,%s,'Fiction','Author','txt','test.txt',%s,%s,%s,'ready')""",
                             (book, owner, len(content), hashlib.sha256(content).hexdigest(), key))
                book_ids.append(book)
            item = conn.execute("""INSERT INTO portrait_items (owner_id,kind,content,origin,actuality)
                VALUES (%s,'belief','Fictional belief','direct_statement','current') RETURNING id""", (owner,)).fetchone()["id"]
            preview = uuid4()
            conn.execute("""INSERT INTO real_reading_previews
                (owner_id,id,book_id,selection,payload,digest,expires_at,state)
                VALUES (%s,%s,%s,'{}','{"messages":["Fictional text"]}','test',now()+interval '1 hour','prepared')""",
                         (owner, preview, book_ids[1]))
        ops.create_backup(source, storage, binary, root / "backup")
        books.remove(db, owner, book_ids[0])
        portrait.delete(db, owner, item, 1)
        with db.connect() as conn:
            conn.execute("DELETE FROM real_reading_previews WHERE owner_id=%s AND id=%s", (owner, preview))
        ops.restore_isolated(source, root / "backup", binary, target, root / "restore", storage)
        metadata = {"source": name, "target": target, "owner": str(owner)}
        (root / "demo.json").write_text(json.dumps(metadata), encoding="utf-8")
        (root / "INCOMPLETE").unlink()
        print(json.dumps(metadata, indent=2))
        return
    metadata = json.loads(ops.checked_path(root / "demo.json").read_text(encoding="utf-8"))
    if (not re.fullmatch(r"reader_132_demo_[a-f0-9]{32}", metadata["source"])
            or not re.fullmatch(r"reader_restore_[a-f0-9]{32}", metadata["target"])):
        raise ops.OperationError("Invalid demo identifiers.")
    source = make_conninfo(base, dbname=metadata["source"])
    result = reconcile(source, root / "source" / "books", binary, root / "backup", metadata["target"],
                       root / "restore", UUID(metadata["owner"]), apply=args.action == "apply",
                       confirm_target=args.confirm_target)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ops.OperationError, OSError, ValueError, KeyError):
        raise SystemExit("Demo failed. Inspect only the isolated test environment; no automatic cleanup.") from None
