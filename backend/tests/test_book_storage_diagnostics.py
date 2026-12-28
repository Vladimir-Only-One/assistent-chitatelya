import hashlib
import logging
from pathlib import Path
from uuid import uuid4

import pytest

from app.book_storage import BookStorage
from app.errors import Problem
from app import books, jobs
from test_library import process_next, upload


def test_storage_diagnostics_do_not_log_paths_or_content(tmp_path, monkeypatch, caplog):
    store = BookStorage(tmp_path / "private-directory")
    key = uuid4()
    with caplog.at_level(logging.WARNING), pytest.raises(Problem, match="book_storage_missing"):
        store.read(key)
    assert str(tmp_path) not in caplog.text and str(key) not in caplog.text
    store.write(key, b"fictional content")
    assert store.read_verified(key, hashlib.sha256(b"fictional content").hexdigest()) == b"fictional content"
    with pytest.raises(Problem, match="book_storage_integrity"):
        store.read_verified(key, "0" * 64)
    def denied(_):
        raise PermissionError(13, "private path")
    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(Problem, match="book_storage_denied"):
        store.read(key)
    assert "private path" not in caplog.text


def test_reprocess_preserves_sections_when_extraction_changes(client, db, monkeypatch):
    response = upload(client, "book.txt", b"A lighthouse shines. Sailors wait.")
    path = "/api/books/" + response.json()["book"]["id"]
    process_next(db)
    before = client.get(path).json()
    assert client.post(path + "/reprocess").status_code == 200
    monkeypatch.setattr(books, "extract_book", lambda *_: ([{
        "heading": None, "page_number": None, "content": "Different extraction."}], {}))
    process_next(db)
    after = client.get(path).json()
    assert after["status"] == "ready" and after["error_code"] == "book_reprocess_changed"
    assert after["sections"] == before["sections"]
    section = before["sections"][0]["id"]
    assert client.get(path + "/sections/" + section).json()["content"] == "A lighthouse shines. Sailors wait."


def test_missing_original_does_not_enqueue_or_change_book(client, db):
    response = upload(client, "book.txt", b"A lighthouse shines.")
    path = "/api/books/" + response.json()["book"]["id"]
    process_next(db)
    with db.connect() as conn:
        key = conn.execute("SELECT storage_key FROM books").fetchone()["storage_key"]
    books.storage(db).delete(key)
    before = client.get(path).json()
    failure = client.post(path + "/reprocess")
    assert failure.status_code == 503 and failure.json()["error"]["code"] == "book_storage_missing"
    assert client.get(path).json()["sections"] == before["sections"]
    assert jobs.claim_job(db) is None
