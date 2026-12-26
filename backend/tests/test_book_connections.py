from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_library import process_next
from test_work_analysis import finish

BASE = "/api/book-connections"


def book(client, db, title, content=None):
    response = client.post("/api/books", data={"title": title, "author": "Автор теста"},
        files={"file": ("test.txt", (content or f"Вымышленный текст {title} о выборе.").encode(), "text/plain")})
    assert response.status_code == 200, response.text
    bid = response.json()["book"]["id"]
    process_next(db)
    detail = client.get("/api/books/" + bid).json()
    return bid, detail["sections"][0]["id"]


def fragment(book):
    return {"book_id": book[0], "section_id": book[1], "offset_char": 0}


def payload(*books):
    return {"topic": "Выбор героя", "book_ids": [b[0] for b in books],
            "fragments": [fragment(b) for b in books], "similarities": "Оба текста о выборе",
            "differences": "Разные обстоятельства", "interpretation": "Возможно, условия меняют решение",
            "limitations": "Выбраны короткие фрагменты"}


def create(client, fields):
    result = client.post(BASE, json=fields)
    assert result.status_code == 201, result.text
    return result.json()


def test_comparison_lifecycle_and_sources(client, db):
    a, b, c = [book(client, db, name) for name in ("А", "Б", "В")]
    choices = client.get(BASE + "/books").json()
    assert len(choices) == 3 and all(x["model"] is None for x in choices)
    options = client.get(f"{BASE}/books/{a[0]}/fragments").json()
    assert options["items"][0]["text"] and options["items"][0]["section_id"] == a[1]
    saved = create(client, payload(a, b, c))
    assert saved["status"] == "draft" and saved["available_source_books"] == 3
    path = BASE + "/" + saved["id"]
    assert client.get(BASE, params={"query": "выбор"}).json()[0]["id"] == saved["id"]
    assert client.post(path + "/confirm", json={"version": 1, "reviewed": False}).status_code == 422
    confirmed = client.post(path + "/confirm", json={"version": 1, "reviewed": True})
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"
    edit = client.patch(path, json={**payload(a, b), "version": confirmed.json()["version"], "topic": "Другой вопрос"})
    assert edit.status_code == 200 and edit.json()["status"] == "draft"
    assert client.patch(path, json={**payload(a, b), "version": 1}).status_code == 409
    preview = client.get(path + "/deletion").json()
    assert preview["book_count"] == 2 and preview["fragment_count"] == 2
    assert client.delete(path, params={"version": preview["version"]}).status_code == 422
    assert client.delete(path, params={"version": preview["version"], "confirmed": "true"}).status_code == 204
    assert client.get(path).status_code == 404 and client.get("/api/books/" + a[0]).status_code == 200


def test_invalid_duplicate_and_insufficient_sources(client, db):
    a, b = [book(client, db, name) for name in ("А", "Б")]
    data = payload(a, b)
    for bad in (
        {**data, "book_ids": [a[0], a[0]]},
        {**data, "fragments": [fragment(a), fragment(a)]},
        {**data, "fragments": [{**fragment(a), "book_id": b[0]}]},
        {**data, "fragments": [{**fragment(a), "offset_char": 3000}]},
        {**data, "fragments": [{**fragment(a), "section_id": str(uuid4())}]},
        {**data, "fragments": [{**fragment(a), "offset_char": 1}]},
    ):
        assert client.post(BASE, json=bad).status_code == 422
    draft = create(client, {**data, "fragments": [fragment(a)]})
    path = BASE + "/" + draft["id"]
    assert client.post(path + "/confirm", json={"version": 1, "reviewed": True}).status_code == 422
    empty = create(client, {**data, "interpretation": "", "fragments": data["fragments"]})
    assert client.post(BASE + "/" + empty["id"] + "/confirm", json={"version": 1, "reviewed": True}).status_code == 422
    with db.connect() as conn:
        conn.execute("UPDATE books SET status='failed' WHERE id=%s", (a[0],))
    assert client.get(f"{BASE}/books/{a[0]}/fragments").status_code == 404
    assert client.post(BASE, json=data).status_code == 422


def test_long_russian_comparison_and_body_limit(client, db):
    a, b = [book(client, db, name) for name in ("А", "Б")]
    data = {**payload(a, b), "similarities": "Я" * 4000, "differences": "Б" * 4000,
            "interpretation": "В" * 6000, "limitations": "Г" * 2000}
    assert client.post(BASE, json=data).status_code == 201
    assert client.post(BASE, json={"topic": "x" * 170000}).status_code == 413


def test_book_and_fragment_loss_demotes_and_preserves_comparison(client, db):
    a, b = [book(client, db, name) for name in ("А", "Б")]
    saved = create(client, payload(a, b))
    path = BASE + "/" + saved["id"]
    assert client.post(path + "/confirm", json={"version": 1, "reviewed": True}).status_code == 200
    assert client.get(f"{BASE}/books/{a[0]}/impact").json()[0]["id"] == saved["id"]
    with db.connect() as conn:
        conn.execute("UPDATE books SET status='delete_failed' WHERE id=%s", (a[0],))
    unavailable = client.get(path).json()
    assert unavailable["status"] == "draft" and unavailable["available_source_books"] == 1 and unavailable["sources_changed"]
    assert next(f for f in unavailable["fragments"] if f["book_id"] == a[0])["text"] is None
    assert client.post(path + "/confirm", json={"version": unavailable["version"], "reviewed": True}).status_code == 422
    assert client.delete("/api/books/" + a[0]).status_code == 204
    after = client.get(path).json()
    assert any(p["book_id"] is None for p in after["books"])
    assert len(after["fragments"]) == 1 and after["status"] == "draft"
    assert client.get(f"{BASE}/books/{a[0]}/impact").status_code == 404


def test_changed_section_invalidates_fragment(client, db):
    a, b = [book(client, db, name) for name in ("А", "Б")]
    saved = create(client, payload(a, b))
    path = BASE + "/" + saved["id"]
    client.post(path + "/confirm", json={"version": 1, "reviewed": True})
    with db.connect() as conn:
        conn.execute("UPDATE book_sections SET content='Новый текст' WHERE id=%s", (a[1],))
    current = client.get(path).json()
    assert current["status"] == "draft" and current["available_source_books"] == 1 and current["sources_changed"]
    assert len(current["fragments"]) == 1


def test_available_model_and_confirmed_knowledge_context(client, db):
    a = book(client, db, "Маяк", "Капитан выбирает путь к маяку. Выбор требует ответственности.")
    run = client.post("/api/books/" + a[0] + "/work", json={})
    assert run.status_code == 202
    finish(db)
    src = client.get("/api/knowledge/sources", params={"source_type": "book_fragment"}).json()[0]
    node = client.post("/api/knowledge/nodes", json={"kind": "concept", "name": "Выбор"}).json()
    path = "/api/knowledge/nodes/" + node["id"]
    linked = client.post(path + "/sources", json={"version": 1, "source_type": "book_fragment",
                                                  "source_id": src["source_id"]}).json()
    assert client.post(path + "/confirm", json={"version": linked["version"]}).status_code == 200
    choice = client.get(BASE + "/books").json()[0]
    assert choice["model"]["summary"] and choice["knowledge"][0]["name"] == "Выбор"


def test_owner_isolation(client, db, stub):
    a, b = [book(client, db, name) for name in ("А", "Б")]
    saved = create(client, payload(a, b))
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users(username) VALUES ('connections-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.get(BASE).json() == [] and other.get(BASE + "/books").json() == []
        assert other.get(BASE + "/" + saved["id"]).status_code == 404
        assert other.get(f"{BASE}/books/{a[0]}/fragments").status_code == 404
        assert other.post(BASE, json=payload(a, b)).status_code == 422
        assert other.delete(BASE + "/" + saved["id"], params={"version": 1, "confirmed": "true"}).status_code == 404


def test_upgrade_11_to_12_preserves_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations(version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version > 11:
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        conn.execute("INSERT INTO users(username) VALUES ('preserved-connections')")
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT 1 FROM users WHERE username='preserved-connections'").fetchone()
        assert conn.execute("SELECT count(*) AS n FROM book_connections").fetchone()["n"] == 0
