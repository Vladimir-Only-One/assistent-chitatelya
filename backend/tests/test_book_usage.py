from decimal import Decimal
from uuid import uuid4

import pytest

from app import books, book_usage
from app.book_contracts import BookMetadata
from app.errors import Problem
from test_library import upload


def insert_usage(conn, book, status, accounted, estimated=None):
    conn.execute("""INSERT INTO ai_usage (id,pilot_id,operation,model,policy_version,price_version,
        payload_hash,status,reserved_usd,accounted_usd,scope_book_id,estimated_usage_usd,input_tokens,output_tokens)
        VALUES (%s,'test','full_reading','fixture','test','test','test',%s,0.5,%s,%s,%s,%s,%s)""",
        (uuid4(), status, Decimal(accounted), book, Decimal(estimated) if estimated else None,
         12 if estimated else None, 4 if estimated else None))


def test_usage_is_read_only_scoped_and_excludes_cancelled(client, db):
    book = upload(client, "test.txt", b"Fiction").json()["book"]["id"]
    other = upload(client, "other.txt", b"Other fiction").json()["book"]["id"]
    empty = client.get(f"/api/books/{book}/usage").json()
    assert empty["completed"] == empty["unknown"] == 0
    assert Decimal(empty["accounted_usd"]) == 0 and empty["estimated_usd"] is None
    with db.connect() as conn:
        insert_usage(conn, book, "succeeded", "0.02", "0.015")
        insert_usage(conn, book, "unknown", "0.5")
        insert_usage(conn, book, "reserved", "0.5")
        insert_usage(conn, book, "cancelled", "0.4")
        insert_usage(conn, other, "succeeded", "9", "8")
        insert_usage(conn, None, "succeeded", "0.003")
        before = conn.execute("SELECT * FROM ai_usage ORDER BY id").fetchall()
    data = client.get(f"/api/books/{book}/usage").json()
    assert (data["completed"], data["unknown"], data["pending"]) == (1, 1, 1)
    assert Decimal(data["accounted_usd"]) == Decimal("1.02")
    assert Decimal(data["provisional_usd"]) == 1
    assert Decimal(data["estimated_usd"]) == Decimal("0.015")
    assert len(data["history"]) == 4
    assert next(r for r in data["history"] if r["status"] == "cancelled")["accounted_usd"] is None
    unlinked = client.get("/api/books/unlinked-usage").json()
    assert unlinked["completed"] == 1 and Decimal(unlinked["accounted_usd"]) == Decimal("0.003")
    with db.connect() as conn:
        assert conn.execute("SELECT * FROM ai_usage ORDER BY id").fetchall() == before


def test_usage_denies_other_owner(client, db):
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users (username) VALUES ('other-usage') RETURNING id").fetchone()["id"]
    book = books.upload(db, owner, "other.txt", b"Other", BookMetadata(title="Other", author="Test"))["book"]["id"]
    assert client.get(f"/api/books/{book}/usage").status_code == 404
    with pytest.raises(Problem):
        book_usage.report(db, owner, book_id=None)
    assert client.get(f"/api/books/{uuid4()}/usage").status_code == 404
