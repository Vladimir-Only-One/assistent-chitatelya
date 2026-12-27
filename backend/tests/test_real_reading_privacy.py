import json
from uuid import uuid4

from fastapi.testclient import TestClient

from app import books, jobs, real_reading_privacy as preview
from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_portrait import item

BASE = "/api/real-reading-privacy"


def setup(client, db):
    response = client.post("/api/books", data={"title": "Вымышленная станция", "author": "Тест"},
                           files={"file": ("fiction.txt", "Хранитель зажёг фонарь. Лодка прибыла утром.".encode(),
                                           "text/plain")})
    assert response.status_code == 200, response.text
    book = response.json()["book"]
    books.process(db, jobs.claim_job(db))
    book = client.get("/api/books/" + book["id"]).json()
    direct = item(client, content="Вымышленное прямое высказывание")
    hypothesis = item(client, origin="hypothesis", content="Закрытая тестовая гипотеза",
                      sources=[{"kind": "manual", "text": "Вымышленное основание"}])
    body = {"book_id": book["id"], "book_version": book["version"],
            "fragments": [{"section_id": book["sections"][0]["id"], "offset": 0, "length": 23}],
            "items": [{"id": direct["id"], "version": direct["version"]}], "model": "gpt-6-luna"}
    return book, direct, hypothesis, body


def prepare(client, body):
    response = client.post(BASE + "/previews", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def confirm(client, p):
    return client.post(BASE + "/previews/" + p["id"] + "/confirm",
                       json={"digest": p["digest"], "confirmed": True})


def test_minimal_preview_consent_and_metadata(client, db, monkeypatch, caplog):
    book, direct, hypothesis, body = setup(client, db)
    options = client.get(BASE + "/candidates").json()
    assert [i["id"] for i in options["allowed"]] == [direct["id"]]
    assert options["excluded"][0]["id"] == hypothesis["id"]
    assert hypothesis["content"] not in json.dumps(options)
    empty = prepare(client, {**body, "items": []})
    assert empty["data"]["context"] == []
    p = prepare(client, body)
    assert p["external_enabled"] is False and p["reserve_usd"] and not p["blockers"]
    assert p["data"]["fragments"][0]["text"] == "Хранитель зажёг фонарь."
    assert p["data"]["context"][0]["text"] == direct["content"]
    assert hypothesis["content"] not in json.dumps(p["messages"], ensure_ascii=False)
    assert confirm(client, p).json()["state"] == "confirmed"
    base = BASE + "/previews/" + p["id"]
    metadata = client.get(base + "/metadata").json()
    listing = client.get(BASE + "/previews").json()
    assert all("payload" not in row and "messages" not in row for row in listing)
    assert any(row["id"] == p["id"] for row in listing)
    assert "messages" not in metadata and "data" not in metadata
    assert direct["content"] not in json.dumps(metadata, ensure_ascii=False)
    assert client.post(base + "/revoke").status_code == 204
    assert client.get(base).status_code == 409
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM real_reading_previews WHERE id=%s", (p["id"],)).fetchone()
        assert "messages" not in row["payload"]
        assert conn.execute("SELECT count(*) n FROM ai_usage").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) n FROM jobs WHERE type='essay'").fetchone()["n"] == 0
    assert client.delete(base).status_code == 204
    assert client.get(base + "/metadata").status_code == 404
    assert direct["content"] not in caplog.text


def test_exclusions_limits_and_owner(client, db, stub):
    book, direct, hypothesis, body = setup(client, db)
    assert client.post(BASE + "/previews", json={**body, "items": [
        {"id": hypothesis["id"], "version": hypothesis["version"]}]}).status_code == 409
    assert client.post(BASE + "/previews", json={**body, "fragments": body["fragments"] * 2}).status_code == 422
    assert client.post(BASE + "/previews", json={**body, "fragments": [
        {**body["fragments"][0], "length": 401}]}).status_code == 422
    p = prepare(client, body)
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as foreign:
        assert foreign.get(BASE + "/candidates").json() == {"allowed": [], "excluded": []}
        assert foreign.get(BASE + "/previews/" + p["id"] + "/metadata").status_code == 404
        assert foreign.post(BASE + "/previews", json=body).status_code == 404
        assert confirm(foreign, p).status_code == 404


def test_stale_price_expiry_and_deletion(client, db):
    book, direct, _, body = setup(client, db)
    unknown = prepare(client, {**body, "model": "gpt-unknown"})
    assert unknown["blockers"] and unknown["reserve_usd"] is None
    assert confirm(client, unknown).status_code == 422
    p = prepare(client, body)
    edit = client.patch("/api/portrait/" + direct["id"], json={"version": direct["version"],
                                                                "content": "Изменённое вымышленное высказывание"})
    assert edit.status_code == 200
    assert confirm(client, p).status_code == 409
    with db.connect() as conn:
        assert "messages" not in conn.execute("SELECT payload FROM real_reading_previews WHERE id=%s",
                                               (p["id"],)).fetchone()["payload"]
    fresh = prepare(client, {**body, "items": []})
    with db.connect() as conn:
        conn.execute("UPDATE real_reading_previews SET expires_at=now()-interval '1 second' WHERE id=%s",
                     (fresh["id"],))
    assert confirm(client, fresh).status_code == 409
    preview.purge(db)
    assert client.get(BASE + "/previews/" + fresh["id"]).status_code == 409
    current = prepare(client, {**body, "items": []})
    assert client.delete("/api/books/" + book["id"]).status_code == 204
    assert client.get(BASE + "/previews/" + current["id"] + "/metadata").status_code == 404


def test_deleting_item_removes_preview(client, db):
    _, direct, _, body = setup(client, db)
    p = prepare(client, body)
    assert client.delete(f"/api/portrait/{direct['id']}?version={direct['version']}").status_code == 204
    assert client.get(BASE + "/previews/" + p["id"] + "/metadata").status_code == 404


def test_message_backed_and_life_context_items_are_excluded(client, db):
    _, _, _, body = setup(client, db)
    message_item = item(client, content="Вымышленная реплика из беседы")
    life = item(client, kind="life_context", content="Вымышленная закрытая ситуация")
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
        source = conn.execute("""INSERT INTO portrait_sources(owner_id,kind,occurred_on)
            VALUES (%s,'message',CURRENT_DATE) RETURNING id""", (owner,)).fetchone()["id"]
        conn.execute("INSERT INTO portrait_item_sources VALUES (%s,%s,%s,0)", (owner, message_item["id"], source))
    options = client.get(BASE + "/candidates").json()
    encoded = json.dumps(options, ensure_ascii=False)
    assert message_item["content"] not in encoded and life["content"] not in encoded
    for row in (message_item, life):
        response = client.post(BASE + "/previews", json={**body, "items": [
            {"id": row["id"], "version": row["version"]}]})
        assert response.status_code == 409
