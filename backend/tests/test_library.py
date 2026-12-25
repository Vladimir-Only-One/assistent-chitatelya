import io
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app import books, jobs
from app.book_extract import extract_book
from app.db import MIGRATIONS, Database, migrate
from app.dependencies import local_profile
from app.errors import Problem
from app.main import create_app
from conftest import ORIGIN

BASE = "/api/books"


def epub(extra=None):
    output = io.BytesIO()
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": '''<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
            <dc:title>Вымышленная книга</dc:title><dc:creator>Автор теста</dc:creator><dc:language>ru</dc:language>
            </metadata><manifest><item id="a" href="a.xhtml"/><item id="b" href="b.xhtml"/>
            <item id="nav" href="nav.xhtml" properties="nav"/></manifest><spine><itemref idref="b"/>
            <itemref idref="a"/></spine></package>''',
        "OEBPS/a.xhtml": "<html><body><h1>Первая</h1><p>Текст А</p><script>опасный код</script></body></html>",
        "OEBPS/b.xhtml": "<html><body><h1>Вторая</h1><p>Текст Б</p></body></html>",
        "OEBPS/nav.xhtml": '<html><body><a href="b.xhtml">Начало</a><a href="a.xhtml">Продолжение</a></body></html>',
    }
    files.update(extra or {})
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return output.getvalue()


def pdf(*texts, encrypted=False):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=300, height=300)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 20 250 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("test-password")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def upload(client, name, data):
    return client.post(BASE, data={"title": "Вымышленная книга", "author": "Автор теста"},
                       files={"file": (name, data, "application/octet-stream")})


def process_next(db):
    claim = jobs.claim_job(db)
    assert claim and claim["type"] == "book"
    books.process(db, claim)
    return claim


@pytest.mark.parametrize(("name", "data", "expected"), [
    ("test.txt", "Текст без BOM".encode(), ["Текст без BOM"]),
    ("bom.txt", "Текст с BOM".encode("utf-8-sig"), ["Текст с BOM"]),
    ("test.epub", epub(), ["Вторая\nТекст Б", "Первая\nТекст А"]),
    ("test.pdf", pdf("Page one", "Page two"), ["Page one", "Page two"]),
])
def test_upload_process_read_reprocess_delete(client, db, name, data, expected):
    response = upload(client, name, data)
    assert response.status_code == 200, response.text
    book = response.json()["book"]
    path = f"{BASE}/{book['id']}"
    assert book["status"] == "queued"
    assert upload(client, name, data).json()["duplicate"]
    process_next(db)
    detail = client.get(path).json()
    assert detail["status"] == "ready"
    sections = detail["sections"]
    assert len(sections) == len(expected)
    for section, text in zip(sections, expected):
        response = client.get(f"{path}/sections/{section['id']}", params={"limit": 4})
        assert response.status_code == 200
        assert response.json()["content"] == text[:4]
        assert client.get(f"{path}/sections/{section['id']}", params={"offset": 4}).json()["content"] == text[4:]
    if name.endswith("epub"):
        assert [section["heading"] for section in sections] == ["Начало", "Продолжение"]
        assert detail["source_metadata"]["language"] == "ru"
    if name.endswith("pdf"):
        assert [section["page_number"] for section in sections] == [1, 2]
    edited = client.patch(path, json={"version": detail["version"], "title": "Новое название", "author": "Автор"})
    assert edited.status_code == 200
    assert client.patch(path, json={"version": detail["version"], "title": "Конфликт", "author": "Автор"}).status_code == 409
    assert client.get(BASE, params={"query": "Новое название"}).json()[0]["id"] == book["id"]
    assert client.post(path + "/reprocess").status_code == 200
    assert client.post(path + "/reprocess").status_code == 409
    process_next(db)
    assert client.get(path).json()["sections"] == sections
    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404
    assert not list(db.settings.book_storage_dir.iterdir())
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM jobs WHERE type='book'").fetchone()["n"] == 0


@pytest.mark.parametrize(("name", "data", "code"), [
    ("bad.txt", b"\xff\xfe", "book_encoding"),
    ("bad.epub", b"PKbroken", "book_damaged"),
    ("bad.pdf", b"%PDF-broken", "book_damaged"),
    ("scan.pdf", pdf(""), "book_no_text"),
    ("locked.pdf", pdf("secret", encrypted=True), "book_protected"),
    ("path.epub", epub({"../escape": "bad"}), "book_archive"),
    ("external.epub", epub({"OEBPS/book.opf": '<package><manifest><item id="x" href="https://example.invalid/x"/></manifest></package>'}), "book_archive"),
    ("locked.epub", epub({"META-INF/encryption.xml": "<encryption/>"}), "book_protected"),
    ("bomb.epub", epub({"huge": "a" * 1000000}), "book_archive"),
])
def test_processing_errors_are_visible_and_atomic(client, db, name, data, code):
    result = upload(client, name, data)
    assert result.status_code == 200, result.text
    path = f"{BASE}/{result.json()['book']['id']}"
    process_next(db)
    book = client.get(path).json()
    assert book["status"] == "failed" and book["error_code"] == code
    assert book["sections"] == []


def test_upload_validation_and_owner_isolation(client, db, stub):
    assert upload(client, "wrong.exe", b"text").status_code == 422
    assert upload(client, "wrong.txt", b"%PDF-1.7").status_code == 422
    assert upload(client, "../escape.txt", b"text").status_code == 422
    assert upload(client, "large.txt", b"x" * (db.settings.book_max_bytes + 1)).status_code == 413
    book = upload(client, "safe.txt", b"Fiction").json()["book"]
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users (username) VALUES ('other-books') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    other = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    path = f"{BASE}/{book['id']}"
    assert other.get(BASE).json() == []
    assert other.get(path).status_code == 404
    assert other.delete(path).status_code == 404
    assert other.post(path + "/reprocess").status_code == 404
    assert client.post(BASE, data={"title": "X"}, headers={"Origin": "http://evil.invalid"}).status_code == 403


def test_epub_toc_fragments_split_a_shared_document():
    data = epub({
        "OEBPS/book.opf": '''<package><manifest><item id="a" href="a.xhtml"/>
            <item id="nav" href="nav.xhtml" properties="nav"/></manifest><spine><itemref idref="a"/></spine></package>''',
        "OEBPS/a.xhtml": '<html><body><h1 id="one">Первая</h1><p>А</p><h1 id="two">Вторая</h1><p>Б</p></body></html>',
        "OEBPS/nav.xhtml": '<html><body><a href="a.xhtml#one">Начало</a><a href="a.xhtml#two">Дальше</a></body></html>',
    })
    sections, _ = extract_book("epub", data)
    assert [section["heading"] for section in sections] == ["Начало", "Дальше"]
    assert sections[0]["content"] == "Первая\nА"
    assert sections[1]["content"] == "Вторая\nБ"


def test_storage_delete_failure_is_visible_and_retryable(client, db, monkeypatch):
    book = upload(client, "test.txt", b"Fiction").json()["book"]
    path = f"{BASE}/{book['id']}"
    original = books.BookStorage.delete

    def fail(*_):
        raise Problem("book_storage")

    monkeypatch.setattr(books.BookStorage, "delete", fail)
    assert client.delete(path).status_code == 503
    assert client.get(path).json()["status"] == "delete_failed"
    monkeypatch.setattr(books.BookStorage, "delete", original)
    assert client.delete(path).status_code == 204


def test_worker_failure_can_be_reprocessed(client, db):
    book = upload(client, "test.txt", b"Fiction").json()["book"]
    claim = jobs.claim_job(db)
    books.fail_claim(db, claim)
    path = f"{BASE}/{book['id']}"
    assert client.get(path).json()["error_code"] == "job_error"
    assert client.post(path + "/reprocess").status_code == 200
    process_next(db)
    assert client.get(path).json()["status"] == "ready"


def test_delete_during_processing_cannot_publish(client, db, monkeypatch):
    book = upload(client, "race.txt", b"Fiction").json()["book"]
    claim = jobs.claim_job(db)
    entered, release = Event(), Event()
    original = books.extract_book

    def slow(format, data):
        entered.set()
        assert release.wait(5)
        return original(format, data)

    monkeypatch.setattr(books, "extract_book", slow)
    with ThreadPoolExecutor() as pool:
        task = pool.submit(books.process, db, claim)
        try:
            assert entered.wait(4)
            assert client.delete(f"{BASE}/{book['id']}").status_code == 204
        finally:
            release.set()
        task.result()
    assert client.get(BASE).json() == []
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM book_sections").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"] == 0


def test_upgrade_from_004_preserves_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in range(1, 5):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        user = conn.execute("SELECT * FROM users").fetchone()
        conn.execute("INSERT INTO dialogs (owner_id,title) VALUES (%s,'Старая беседа')", (user["id"],))
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT * FROM users").fetchone() == user
        assert conn.execute("SELECT title FROM dialogs").fetchone()["title"] == "Старая беседа"
