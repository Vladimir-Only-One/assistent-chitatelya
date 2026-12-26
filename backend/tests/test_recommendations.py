from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_book_connections import book, create as connection, payload
from test_portrait import item as portrait

BASE = "/api/recommendations"


def run(client, goal):
    r = client.post(BASE + "/runs", json={"goal": goal})
    assert r.status_code == 201, r.text
    return r.json()


def settings(client, **changes):
    current = client.get(BASE + "/settings").json()
    r = client.put(BASE + "/settings", json={**current, **changes})
    assert r.status_code == 200, r.text
    return r.json()


def decide(client, entry, state, reason=""):
    return client.put(BASE + "/entries/" + entry["id"] + "/decision",
                      json={"version": entry["decision_version"], "state": state, "reason": reason})


def test_goal_interests_and_no_personal_context(client, db, stub):
    bid, _ = book(client, db, "Философия выбора")
    interest = next(t for t in client.get("/api/interests").json() if t["name"] == "Философия")
    portrait(client, content="Мне интересна философия")
    first = run(client, "Выбор")
    assert [i["target_id"] for i in first["items"]] == [bid]
    assert all(r["basis"] == "goal" for r in first["items"][0]["reasons"])
    configured = settings(client, use_interests=True, use_portrait=True, interest_ids=[interest["id"]])
    with TestClient(create_app(db.settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN}) as restarted:
        assert restarted.get(BASE + "/settings").json() == configured
    second = run(client, "Другая цель")
    entry = next(i for i in second["items"] if i["target_id"] == bid)
    assert {r["basis"] for r in entry["reasons"]} == {"interest", "portrait"}
    assert any(i["target_kind"] == "interest" for i in second["items"])
    settings(client, use_interests=False, use_portrait=False, interest_ids=[])
    old = client.get(BASE + "/runs/" + second["id"]).json()
    assert all(not i["reasons"] and i["insufficient"] for i in old["items"])
    assert stub.calls == []


def test_rejection_undo_persistence_and_versions(client, db, stub):
    bid, _ = book(client, db, "Маяк")
    first = run(client, "Маяк")["items"][0]
    assert decide(client, first, "rejected", "Уже прочитано").status_code == 200
    assert decide(client, first, "saved").status_code == 409
    assert run(client, "Маяк")["items"] == []
    app = create_app(db.settings, stub)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as restarted:
        rejected = restarted.get(BASE + "/decisions").json()[0]
        assert rejected["state"] == "rejected" and rejected["decision_reason"] == "Уже прочитано"
        assert decide(restarted, rejected, "none").status_code == 200
        fresh = run(restarted, "Маяк")["items"][0]
        assert fresh["target_id"] == bid
        assert decide(restarted, fresh, "saved").status_code == 200
        assert restarted.get(BASE + "/decisions").json()[0]["state"] == "saved"


def test_confirmed_knowledge_and_connection_revalidated(client, db):
    a, b = [book(client, db, title) for title in ("Маяк", "Остров")]
    sources = client.get("/api/knowledge/sources", params={"source_type": "book_fragment"}).json()
    src = next(s for s in sources if s["book_id"] == a[0])
    node = client.post("/api/knowledge/nodes", json={"kind": "concept", "name": "Ответственность"}).json()
    path = "/api/knowledge/nodes/" + node["id"]
    linked = client.post(path + "/sources", json={"version": 1, "source_type": "book_fragment",
                                                  "source_id": src["source_id"]}).json()
    assert client.post(path + "/confirm", json={"version": linked["version"]}).status_code == 200
    comp = connection(client, payload(a, b))
    confirmed = client.post("/api/book-connections/" + comp["id"] + "/confirm",
                            json={"version": 1, "reviewed": True})
    assert confirmed.status_code == 200
    r = run(client, "Ответственность выбор")
    first = next(i for i in r["items"] if i["target_id"] == a[0])
    assert any(x["kind"] == "knowledge" for x in first["reasons"])
    assert any(x["kind"] == "connection" for x in first["reasons"])
    assert decide(client, first, "saved").status_code == 200
    assert client.delete("/api/books/" + a[0]).status_code == 204
    assert all(i["target_id"] != a[0] for i in client.get(BASE + "/runs/" + r["id"]).json()["items"])
    saved = client.get(BASE + "/decisions").json()[0]
    assert not saved["available"] and saved["insufficient"] and saved["title"] is None
    assert decide(client, saved, "saved").status_code == 409
    assert decide(client, saved, "none").status_code == 200
    other = next(i for i in client.get(BASE + "/runs/" + r["id"]).json()["items"] if i["target_id"] == b[0])
    assert other["insufficient"] and not any(x["kind"] == "connection" for x in other["reasons"])


def test_empty_invalid_settings_and_isolation(client, db, stub):
    assert run(client, "Нет совпадений")["items"] == []
    assert client.post(BASE + "/runs", json={"goal": " "}).status_code == 422
    assert client.put(BASE + "/settings", json={"version": 0, "use_interests": True,
        "use_portrait": False, "interest_ids": [str(uuid4())]}).status_code == 422
    bid, _ = book(client, db, "Маяк")
    r = run(client, "Маяк")
    entry = r["items"][0]
    settings(client, use_portrait=True)
    assert client.put(BASE + "/settings", json={"version": 0, "use_interests": False,
                                               "use_portrait": False}).status_code == 409
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users(username) VALUES ('recommendations-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.get(BASE + "/latest").json() is None
        assert other.get(BASE + "/runs/" + r["id"]).status_code == 404
        assert decide(other, entry, "saved").status_code == 404
        assert run(other, "Маяк")["items"] == []
        assert other.get(BASE + "/decisions").json() == []


def test_upgrade_13_to_14(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations(version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version > 13:
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        conn.execute("INSERT INTO users(username) VALUES ('preserved-recommendations')")
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT 1 FROM users WHERE username='preserved-recommendations'").fetchone()
        assert conn.execute("SELECT count(*) AS n FROM recommendation_runs").fetchone()["n"] == 0
