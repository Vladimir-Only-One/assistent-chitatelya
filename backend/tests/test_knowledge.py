from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_discussion import essay_for, selection
from test_work_analysis import ready_book

BASE = "/api/knowledge"


def node(client, name, kind="concept"):
    response = client.post(BASE + "/nodes", json={"kind": kind, "name": name, "description": "Описание"})
    assert response.status_code == 201, response.text
    return response.json()


def edge(client, a, b, kind="supports"):
    response = client.post(BASE + "/edges", json={"from_id": a["id"], "to_id": b["id"],
                                                  "kind": kind, "explanation": "Проверяемая связь"})
    assert response.status_code == 201, response.text
    return response.json()


def source(client, group, item, src):
    response = client.post(f"{BASE}/{group}/{item['id']}/sources", json={
        "version": item["version"], "source_type": src["source_type"], "source_id": src["source_id"]})
    assert response.status_code == 201, response.text
    return response.json()


def confirm(client, group, item):
    response = client.post(f"{BASE}/{group}/{item['id']}/confirm", json={"version": item["version"]})
    assert response.status_code == 200, response.text
    return response.json()


def test_knowledge_lifecycle_and_filters(client, db):
    essay_for(client, db)
    src = client.get(BASE + "/sources", params={"source_type": "book_fragment"}).json()[0]
    assert src["text"] and src["book_id"] and src["section_id"]
    a = node(client, "Ответственность")
    b = node(client, "Выбор")
    q = node(client, "Почему выбирать?", "question")
    assert client.post(BASE + "/nodes", json={"kind": "concept", "name": " ответственность "}).status_code == 409
    assert client.post(f"{BASE}/nodes/{a['id']}/confirm", json={"version": 1}).status_code == 422
    assert client.post(f"{BASE}/nodes/{a['id']}/sources", json={
        "version": 1, "source_type": "book_fragment", "source_id": str(uuid4())}).status_code == 404
    assert client.get(BASE + "/nodes", params={"kind": "question", "query": "почему"}).json()[0]["id"] == q["id"]
    a = source(client, "nodes", a, src)
    assert a["sources"][0]["text"] and a["status"] == "draft"
    assert client.post(f"{BASE}/nodes/{a['id']}/sources", json={
        "version": a["version"], "source_type": src["source_type"], "source_id": src["source_id"]}).status_code == 409
    a = confirm(client, "nodes", a)
    b = confirm(client, "nodes", source(client, "nodes", b, src))
    e = edge(client, a, b)
    assert client.post(BASE + "/edges", json={"from_id": a["id"], "to_id": a["id"],
        "kind": "supports", "explanation": "Самоссылка"}).status_code == 422
    assert client.post(BASE + "/edges", json={"from_id": a["id"], "to_id": b["id"],
        "kind": "supports", "explanation": "Повтор"}).status_code == 409
    e = confirm(client, "edges", source(client, "edges", e, src))
    assert client.get(BASE + "/edges", params={"status": "confirmed", "source_type": "book_fragment"}).json()[0]["from_name"] == a["name"]
    assert len(client.get(BASE + "/nodes", params={"status": "confirmed", "source_type": "book_fragment"}).json()) == 2
    assert client.get(f"{BASE}/sources/{src['source_type']}/{src['source_id']}").json()["text"]
    changed = client.patch(f"{BASE}/nodes/{a['id']}", json={
        "version": a["version"], "kind": "concept", "name": "Ответственный выбор", "description": "Уточнение"})
    assert changed.status_code == 200 and changed.json()["status"] == "draft"
    assert client.get(f"{BASE}/edges/{e['id']}").json()["status"] == "draft"
    assert client.patch(f"{BASE}/nodes/{a['id']}", json={
        "version": a["version"], "kind": "concept", "name": "Устаревшее"}).status_code == 409
    e = client.get(f"{BASE}/edges/{e['id']}").json()
    assert client.post(f"{BASE}/edges/{e['id']}/confirm", json={"version": e["version"]}).status_code == 422
    preview = client.get(f"{BASE}/nodes/{a['id']}/deletion").json()
    assert [x["id"] for x in preview["edges"]] == [e["id"]]
    edge(client, a, q, "asks")
    params = {"version": preview["version"], "impact": preview["impact"], "confirmed": "true"}
    assert client.delete(f"{BASE}/nodes/{a['id']}", params=params).status_code == 409
    preview = client.get(f"{BASE}/nodes/{a['id']}/deletion").json()
    params.update(version=preview["version"], impact=preview["impact"])
    assert client.delete(f"{BASE}/nodes/{a['id']}", params={**params, "confirmed": "false"}).status_code == 422
    assert client.delete(f"{BASE}/nodes/{a['id']}", params=params).status_code == 204
    assert client.get(f"{BASE}/edges/{e['id']}").status_code == 404
    assert client.get(f"{BASE}/nodes/{b['id']}").status_code == 200


def test_reflection_changes_deletion_and_private_sources(client, db):
    _, _, essay = essay_for(client, db)
    saved = client.post("/api/discussion/reflections", json={
        **selection(essay), "request_key": str(uuid4()), "kind": "question", "content": "Почему герой молчит?"})
    assert saved.status_code == 201
    rid = saved.json()["id"]
    session = client.post("/api/interviews", json={"mode": "free", "scenario": "general",
        "goal": "Выбор", "acknowledged": True}).json()["session"]["id"]
    reflection = client.post(f"/api/interviews/{session}/reflections", json={
        "request_key": str(uuid4()), "kind": "reflection", "content": "Выбор зависит от контекста"})
    assert reflection.status_code == 200, reflection.text
    cid = reflection.json()["reflections"][0]["id"]
    sources = client.get(BASE + "/sources").json()
    reading = next(s for s in sources if s["source_id"] == rid)
    conversation = next(s for s in sources if s["source_id"] == cid)
    assert reading["essay_id"] and conversation["session_id"] == session
    a = confirm(client, "nodes", source(client, "nodes", node(client, "Молчание"), reading))
    b = confirm(client, "nodes", source(client, "nodes", node(client, "Контекст"), conversation))
    e = confirm(client, "edges", source(client, "edges", edge(client, a, b), reading))
    updated = client.patch(f"/api/discussion/reflections/{rid}", json={
        "version": 1, "content": "Почему герой изменил решение?", "status": "open"})
    assert updated.status_code == 200
    assert client.get(f"{BASE}/nodes/{a['id']}").json()["status"] == "draft"
    assert client.get(f"{BASE}/edges/{e['id']}").json()["status"] == "draft"
    assert client.delete(f"/api/discussion/reflections/{rid}").status_code == 204
    assert client.get(f"{BASE}/nodes/{a['id']}").json()["sources"] == []
    assert client.delete(f"/api/interviews/{session}/reflections/{cid}").status_code == 200
    assert client.get(f"{BASE}/nodes/{b['id']}").json()["status"] == "draft"
    private = client.post("/api/interviews", json={"mode": "private", "scenario": "general",
        "goal": "Закрытая тема", "acknowledged": True})
    assert private.status_code == 201
    assert all(s["session_id"] != private.json()["session"]["id"] for s in client.get(BASE + "/sources").json())


def test_knowledge_owner_isolation(client, db, stub):
    essay_for(client, db)
    src = client.get(BASE + "/sources").json()[0]
    a = node(client, "Чужой элемент")
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users(username) VALUES ('knowledge-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.get(BASE + "/nodes").json() == []
        assert other.get(BASE + "/sources").json() == []
        assert other.get(f"{BASE}/nodes/{a['id']}").status_code == 404
        b = node(other, "Свой элемент")
        assert other.post(f"{BASE}/nodes/{b['id']}/sources", json={"version": 1,
            "source_type": src["source_type"], "source_id": src["source_id"]}).status_code == 404
        assert other.post(BASE + "/edges", json={"from_id": b["id"], "to_id": a["id"],
            "kind": "relates", "explanation": "Чужая ссылка"}).status_code == 404


def test_book_fragments_without_analysis_and_cascade(client, db):
    path = ready_book(client, db)
    src = client.get(BASE + "/sources", params={"source_type": "book_fragment"}).json()[0]
    assert src["book_id"] == path.rsplit("/", 1)[-1] and src["offset_char"] == 0
    a = confirm(client, "nodes", source(client, "nodes", node(client, "Первое"), src))
    b = confirm(client, "nodes", source(client, "nodes", node(client, "Второе"), src))
    e = edge(client, a, b, "relates")
    assert client.post(BASE + "/edges", json={"from_id": b["id"], "to_id": a["id"],
        "kind": "relates", "explanation": "Обратный повтор"}).status_code == 409
    changed = client.patch(f"{BASE}/edges/{e['id']}", json={"version": e["version"],
        "from_id": a["id"], "to_id": b["id"], "kind": "supports", "explanation": "Уточнение"})
    assert changed.status_code == 200 and changed.json()["kind"] == "supports"
    with db.connect() as conn:
        conn.execute("UPDATE books SET status='delete_failed' WHERE id=%s", (src["book_id"],))
    assert client.get(f"{BASE}/nodes/{a['id']}").json()["status"] == "draft"
    assert client.get(BASE + "/sources").json() == []
    assert client.delete(path).status_code == 204
    for item in (a, b):
        stored = client.get(f"{BASE}/nodes/{item['id']}").json()
        assert stored["status"] == "draft" and stored["sources"] == []


def test_upgrade_10_to_11_preserves_existing_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations(version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version > 10:
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        conn.execute("INSERT INTO users(username) VALUES ('preserved-knowledge')")
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT username FROM users WHERE username='preserved-knowledge'").fetchone()
        assert conn.execute("SELECT count(*) AS n FROM knowledge_nodes").fetchone()["n"] == 0
