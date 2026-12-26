from uuid import uuid4
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.discussion import context_for
from app.interview_model import FixtureInterview
from app.llm import Completion
from app.main import create_app
from conftest import ORIGIN
from test_personalized_reading import setup_book, create, finish_reading, item


def key():
    return str(uuid4())


def essay_for(client, db, **options):
    path, run = setup_book(client, db)
    essay, _ = create(client, path, run, **options)
    finish_reading(db)
    url = path + "/readings/" + essay["id"]
    result = client.get(url).json()
    assert result["status"] == "ready"
    return path, url, result


def selection(essay):
    note = essay["result"]["notes"][0]
    return {"essay_id": essay["id"], "paragraph": note["paragraph"], "note_index": 0}


def start(client, selected):
    response = client.post("/api/discussion/sessions", json={**selected, "request_key": key()})
    assert response.status_code == 201, response.text
    return response.json()["session"]["id"]


def send(client, session, content):
    response = client.post(f"/api/interviews/{session}/messages", json={"request_key": key(), "content": content})
    assert response.status_code == 200, response.text
    return response.json()


def test_discussion_sources_candidates_and_immutable_essay(client, db):
    _, url, essay = essay_for(client, db)
    selected = selection(essay)
    payload = {**selected, "request_key": key()}
    response = client.post("/api/discussion/sessions", json=payload)
    assert response.status_code == 201
    session = response.json()["session"]["id"]
    assert client.post("/api/discussion/sessions", json=payload).json()["session"]["id"] == session
    assert client.post("/api/discussion/sessions", json={**payload, "paragraph": 999}).status_code == 409
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local'").fetchone()
        if not owner:
            owner = conn.execute("SELECT owner_id AS id FROM reading_essays WHERE id=%s", (essay["id"],)).fetchone()
        context = context_for(conn, owner["id"], session)
        assert context["author_text"] and context["essay_text"] and context["essay_note"]
        assert context["essay_version"] == 1
    send(client, session, "Я считаю, что герой мог выбрать иначе.")
    send(client, session, "Я считаю, что обстоятельства важны.")
    candidates = client.get(f"/api/interviews/{session}/candidates").json()
    assert len(candidates) == 2
    assert all(c["evidence"][0]["content"].startswith("Я считаю") for c in candidates)
    assert client.get("/api/portrait").json() == []
    for candidate, decision in zip(candidates, ("accept", "reject")):
        result = client.post(f"/api/interviews/{session}/candidates/{candidate['id']}/review",
                             json={"version": candidate["version"], "decision": decision})
        assert result.status_code == 200, result.text
    assert len(client.get("/api/portrait").json()) == 1
    assert client.get(url).json()["result"] == essay["result"]
    send(client, session, "Продолжим обсуждение.")
    assert len(client.get(f"/api/interviews/{session}/candidates").json()) == 2
    assert client.post(f"/api/interviews/{session}/pause").status_code == 200
    assert client.post(f"/api/interviews/{session}/messages", json={"request_key": key(), "content": "Проверка"}).status_code == 409
    assert client.post(f"/api/interviews/{session}/resume").status_code == 200


def test_reflections_reopen_edit_filter_and_delete(client, db):
    _, url, essay = essay_for(client, db)
    payload = {**selection(essay), "request_key": key(), "kind": "question", "content": "Почему герой молчит?"}
    response = client.post("/api/discussion/reflections", json=payload)
    assert response.status_code == 201, response.text
    record = response.json()
    assert client.post("/api/discussion/reflections", json=payload).json()["id"] == record["id"]
    rid = record["id"]
    assert client.get("/api/discussion/reflections", params={"query": "молчит", "status": "open"}).json()[0]["id"] == rid
    updated = client.patch(f"/api/discussion/reflections/{rid}",
                           json={"version": 1, "content": "Почему он молчит?", "status": "closed"})
    assert updated.status_code == 200
    assert client.patch(f"/api/discussion/reflections/{rid}",
                        json={"version": 1, "content": "Старый текст", "status": "open"}).status_code == 409
    assert client.get("/api/discussion/reflections", params={"status": "open"}).json() == []
    endpoint = f"/api/discussion/reflections/{rid}/discussion"
    first = client.post(endpoint, json={"request_key": key()}).json()
    session = first["session"]["id"]
    assert client.post(endpoint, json={"request_key": key()}).json()["session"]["id"] == session
    send(client, session, "Уточним вопрос.")
    assert client.delete(f"/api/discussion/reflections/{rid}").status_code == 204
    assert client.get(f"/api/interviews/{session}").status_code == 200
    assert client.get(url).status_code == 200


def test_deleting_source_erases_linked_dialog_and_portrait(client, db):
    path, url, essay = essay_for(client, db)
    selected = selection(essay)
    session = start(client, selected)
    send(client, session, "Я считаю, что выбор важен.")
    candidate = client.get(f"/api/interviews/{session}/candidates").json()[0]
    result = client.post(f"/api/interviews/{session}/candidates/{candidate['id']}/review",
                         json={"version": 1, "decision": "accept"})
    assert result.status_code == 200
    saved = client.post("/api/discussion/reflections", json={
        **selected, "request_key": key(), "kind": "question", "content": "Что изменилось?", "session_id": session})
    assert saved.status_code == 201
    assert client.delete(url).status_code == 204
    assert client.get(f"/api/interviews/{session}").status_code == 404
    assert client.get("/api/discussion/reflections").json() == []
    assert client.get("/api/portrait").json() == []
    assert client.delete(path).status_code == 204


def test_owner_isolation_and_invalid_selection(client, db, stub):
    _, _, essay = essay_for(client, db)
    selected = selection(essay)
    session = start(client, selected)
    assert client.post("/api/discussion/sessions", json={**selected, "note_index": 9999, "request_key": key()}).status_code == 422
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users (username) VALUES ('discussion-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.post("/api/discussion/sessions", json={**selected, "request_key": key()}).status_code == 404
        assert other.post("/api/discussion/reflections", json={
            **selected, "request_key": key(), "kind": "reflection", "content": "Чужая запись"}).status_code == 404
        assert other.get("/api/discussion/reflections").json() == []
        assert other.post(f"/api/discussion/sessions/{session}/complete").status_code == 404
        assert other.post(f"/api/discussion/sessions/{session}/reopen").status_code == 404


def test_explicit_revision_requires_review_and_source_deletion(client, db):
    _, url, essay = essay_for(client, db)
    original = item(client, "Выбор зависит от обстоятельств")
    response = client.post("/api/discussion/sessions", json={
        **selection(essay), "request_key": key(), "use_portrait": True})
    session = response.json()["session"]["id"]
    send(client, session, "Уточняю: выбор зависит также от последствий")
    candidates = client.get(f"/api/interviews/{session}/candidates").json()
    assert candidates[0]["proposal"]["target_id"] == original["id"]
    assert client.get("/api/portrait/" + original["id"]).json()["version"] == 1
    result = client.post(f"/api/interviews/{session}/candidates/{candidates[0]['id']}/review",
                         json={"version": 1, "decision": "accept"})
    assert result.status_code == 200, result.text
    assert client.get("/api/portrait/" + original["id"]).json()["version"] == 2
    assert client.delete(url).status_code == 204
    restored = client.get("/api/portrait/" + original["id"])
    assert restored.status_code == 200
    assert restored.json()["content"] == original["content"]


def test_rejected_evidence_does_not_repeat_and_assistant_cannot_be_evidence(client, db, monkeypatch):
    _, _, essay = essay_for(client, db)
    session = start(client, selection(essay))
    original = FixtureInterview.run
    forged = False

    def repeated(self, role, data):
        if role != "analyst":
            return original(self, role, data)
        source = data["user_messages"][0]
        evidence = next(m for m in data["messages"] if m["role"] == "assistant") if forged else source
        proposal = dict(kind="belief", content=source["content"], origin="direct_statement",
                        evidence_ids=[evidence["id"]], conditions=None, valid_from=None, valid_until=None,
                        clarification=None, target_id=None, target_version=None)
        return Completion(json.dumps({"candidates": [proposal]}, ensure_ascii=False), "fixture")

    monkeypatch.setattr(FixtureInterview, "run", repeated)
    send(client, session, "Я считаю, что выбор важен.")
    candidate = client.get(f"/api/interviews/{session}/candidates").json()[0]
    assert client.post(f"/api/interviews/{session}/candidates/{candidate['id']}/review",
                       json={"version": 1, "decision": "reject"}).status_code == 200
    send(client, session, "Можно продолжить.")
    assert len(client.get(f"/api/interviews/{session}/candidates").json()) == 1
    forged = True
    response = client.post(f"/api/interviews/{session}/messages",
                           json={"request_key": key(), "content": "Проверка основания."})
    assert response.status_code == 502
    assert len(client.get(f"/api/interviews/{session}/candidates").json()) == 1


def test_complete_and_reopen_preserve_history(client, db):
    _, url, essay = essay_for(client, db)
    session = start(client, selection(essay))
    send(client, session, "Я считаю, что выбор важен.")
    base = f"/api/discussion/sessions/{session}"
    before = client.get(f"/api/interviews/{session}").json()
    completed = client.post(base + "/complete")
    assert completed.status_code == 200
    result = completed.json()
    assert result["session"]["status"] == "completed" and result["session"]["is_discussion"]
    assert result["messages"] == before["messages"]
    assert result["session"]["version"] == before["session"]["version"] + 1
    assert client.post(base + "/complete").json()["session"]["version"] == result["session"]["version"]
    assert client.post(f"/api/interviews/{session}/pause").status_code == 409
    assert client.post(f"/api/interviews/{session}/resume").status_code == 409
    blocked = client.post(f"/api/interviews/{session}/messages", json={"request_key": key(), "content": "Новая реплика"})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "interview_completed"
    reopened = client.post(base + "/reopen")
    assert reopened.status_code == 200
    assert reopened.json()["session"]["status"] == "active"
    assert reopened.json()["messages"] == before["messages"]
    send(client, session, "Продолжим обсуждение.")
    saved = client.post("/api/discussion/reflections", json={
        **selection(essay), "request_key": key(), "kind": "question", "content": "Почему?", "session_id": session})
    assert saved.status_code == 201
    assert client.post(base + "/complete").status_code == 200
    via_list = client.post(f"/api/discussion/reflections/{saved.json()['id']}/discussion", json={"request_key": key()})
    assert via_list.status_code == 200 and via_list.json()["session"]["status"] == "active"
    assert via_list.json()["session"]["id"] == session
    assert client.get(url).json()["result"] == essay["result"]
    ordinary = client.post("/api/interviews", json={"mode": "interview", "acknowledged": True}).json()["session"]["id"]
    assert client.post(f"/api/discussion/sessions/{ordinary}/complete").status_code == 404


def test_completion_fences_inflight_answer(client, db, monkeypatch):
    _, _, essay = essay_for(client, db)
    session = start(client, selection(essay))
    entered, release = Event(), Event()
    original = FixtureInterview.run

    def slow(self, role, data):
        if role == "companion":
            entered.set()
            assert release.wait(10)
        return original(self, role, data)

    monkeypatch.setattr(FixtureInterview, "run", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(client.post, f"/api/interviews/{session}/messages",
                           json={"request_key": key(), "content": "Я считаю, что выбор важен."})
        assert entered.wait(10)
        try:
            completed = client.post(f"/api/discussion/sessions/{session}/complete")
            assert completed.status_code == 200
        finally:
            release.set()
        assert task.result(timeout=10).status_code == 409
    view = client.get(f"/api/interviews/{session}").json()
    assert view["session"]["status"] == "completed"
    assert [m["role"] for m in view["messages"]] == ["user"]
    assert view["operations"][-1]["error_code"] == "interview_completed"


def test_migration_007_preserves_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in range(1, 8):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        owner = conn.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
        conn.execute("""INSERT INTO portrait_items (owner_id,kind,content,origin,actuality)
                        VALUES (%s,'belief','Тестовое основание','direct_statement','current')""", (owner,))
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT content FROM portrait_items WHERE owner_id=%s", (owner,)).fetchone()["content"] == "Тестовое основание"
