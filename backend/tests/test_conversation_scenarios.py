from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app import portrait
from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.interview_model import FixtureInterview, OpenAIInterview
from app.main import create_app
from conftest import ORIGIN


def key():
    return str(uuid4())


def start(client, scenario="general", mode="free", **extra):
    response = client.post("/api/interviews", json={
        "mode": mode, "scenario": scenario, "goal": "Выбор решения", "acknowledged": True, **extra})
    assert response.status_code == 201, response.text
    return response.json()["session"]


def send(client, session, content, private=False, request_key=None):
    return client.post(f"/api/interviews/{session}/messages", params={"private_session": private},
                       json={"request_key": request_key or key(), "content": content})


@pytest.mark.parametrize(("scenario", "question"), [
    ("inquiry", "главный вопрос"), ("argument", "тезис"), ("debate", "позиции"),
])
def test_scenario_turns_and_opt_out(client, db, monkeypatch, scenario, question):
    def forbidden(*args, **kwargs):
        raise AssertionError("Portrait must not be read when disabled")

    monkeypatch.setattr(portrait, "list_items", forbidden)
    calls = []
    original = FixtureInterview.run

    def inspect(self, role, data):
        calls.append((role, data))
        return original(self, role, data)

    monkeypatch.setattr(FixtureInterview, "run", inspect)
    session = start(client, scenario, use_portrait=False)["id"]
    first = send(client, session, "Я считаю, что выбор важен.")
    assert first.status_code == 200
    assert question in first.json()["messages"][-1]["content"]
    second = send(client, session, "Потому что последствия различаются.")
    assert second.status_code == 200
    assert "причину" in second.json()["messages"][-1]["content"]
    assert all(data.get("portrait", []) == [] and data.get("targets", []) == [] for _, data in calls)
    assert len(client.get(f"/api/interviews/{session}/candidates").json()) == 1


def test_switch_status_reflections_and_retries(client):
    session = start(client, "argument")["id"]
    before = send(client, session, "Первое основание.").json()
    base = f"/api/interviews/{session}"
    change = {"request_key": key(), "version": before["session"]["version"], "scenario": "debate", "goal": "Другая тема"}
    switched = client.post(base + "/scenario", json=change)
    assert switched.status_code == 200, switched.text
    result = switched.json()
    assert result["session"]["scenario"] == "debate" and result["messages"] == before["messages"]
    assert [event["scenario"] for event in result["scenario_events"]] == ["argument", "debate"]
    assert client.post(base + "/scenario", json=change).json()["scenario_events"] == result["scenario_events"]
    assert client.post(base + "/scenario", json={**change, "goal": "Иная цель"}).status_code == 409
    assert client.post(base + "/scenario", json={**change, "request_key": key()}).status_code == 409
    assert client.post(base + "/pause").json()["session"]["status"] == "paused"
    assert send(client, session, "На паузе").status_code == 409
    assert client.post(base + "/resume").json()["session"]["status"] == "active"
    assert client.post(base + "/complete").json()["session"]["status"] == "completed"
    assert send(client, session, "После завершения").status_code == 409
    assert client.post(base + "/reopen").json()["session"]["status"] == "active"
    assert send(client, session, "Продолжим.").status_code == 200
    note = {"request_key": key(), "kind": "question", "content": "Какие позиции возможны?"}
    saved = client.post(base + "/reflections", json=note)
    assert saved.status_code == 200
    assert len(client.post(base + "/reflections", json=note).json()["reflections"]) == 1
    assert client.post(base + "/reflections", json={**note, "content": "Другой текст"}).status_code == 409
    assert client.delete(base + "/reflections/" + saved.json()["reflections"][0]["id"]).status_code == 200
    assert client.delete(base).status_code == 204
    assert client.get(base).status_code == 404


def test_private_scenario_never_persists_or_proposes(client, db):
    session = start(client, "inquiry", mode="private")["id"]
    base = f"/api/interviews/{session}"
    first = send(client, session, "Я считаю, что это важно.", private=True)
    assert first.status_code == 200 and first.json()["reflections"] == []
    change = {"request_key": key(), "version": first.json()["session"]["version"], "scenario": "argument", "goal": "Новая тема"}
    switched = client.post(base + "/scenario", params={"private_session": True}, json=change)
    assert switched.status_code == 200
    assert client.post(base + "/scenario", params={"private_session": True}, json=change).status_code == 200
    assert client.get(base).status_code == 404
    assert client.get(base + "/candidates").status_code == 404
    assert client.post(base + "/reflections", json={"request_key": key(), "kind": "question", "content": "Вопрос"}).status_code == 404
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM interview_sessions").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM interview_scenario_events").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM messages").fetchone()["n"] == 0
    assert client.delete(base, params={"private_session": True}).status_code == 204
    assert client.get(base, params={"private_session": True}).status_code == 410


def test_invalid_scenarios(client):
    assert client.post("/api/interviews", json={"mode": "free", "scenario": "argument", "acknowledged": True}).status_code == 422
    assert client.post("/api/interviews", json={"mode": "interview", "scenario": "debate", "goal": "Тема", "acknowledged": True}).status_code == 422
    assert client.post("/api/interviews", json={"mode": "private", "scenario": "debate", "goal": "Тема",
                                                "use_portrait": True, "acknowledged": True}).status_code == 422


@pytest.mark.parametrize("mode", ["free", "private"])
def test_creation_is_idempotent(client, mode):
    payload = {"request_key": key(), "mode": mode, "scenario": "inquiry", "goal": "Выбор", "acknowledged": True}
    first = client.post("/api/interviews", json=payload)
    assert first.status_code == 201
    again = client.post("/api/interviews", json=payload)
    assert again.status_code == 201 and again.json()["session"]["id"] == first.json()["session"]["id"]
    assert client.post("/api/interviews", json={**payload, "goal": "Другая цель"}).status_code == 409


def test_scenario_owner_isolation(client, db, stub):
    session = start(client, "argument")["id"]
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users (username) VALUES ('scenario-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        base = f"/api/interviews/{session}"
        assert other.get(base).status_code == 404
        assert other.post(base + "/scenario", json={"request_key": key(), "version": 1,
                          "scenario": "debate", "goal": "Другая тема"}).status_code == 404
        assert other.post(base + "/complete").status_code == 404
        assert other.post(base + "/reflections", json={"request_key": key(), "kind": "question", "content": "Вопрос"}).status_code == 404
        assert other.delete(base).status_code == 404


def test_only_allowed_portrait_context_is_used(client, monkeypatch):
    direct = client.post("/api/portrait", json={"kind": "belief", "origin": "direct_statement",
                                               "content": "Выбор важен"}).json()
    hypothesis = client.post("/api/portrait", json={"kind": "belief", "origin": "hypothesis",
        "content": "Отклонённая гипотеза", "sources": [{"kind": "manual", "text": "Тестовое основание"}]}).json()
    assert client.post(f"/api/portrait/{hypothesis['id']}/review",
                       json={"version": 1, "confirmation": "rejected"}).status_code == 200
    calls = []
    original = FixtureInterview.run

    def inspect(self, role, data):
        calls.append(data)
        return original(self, role, data)

    monkeypatch.setattr(FixtureInterview, "run", inspect)
    session = start(client, "inquiry", use_portrait=True)["id"]
    assert send(client, session, "Выбор важен.").status_code == 200
    contexts = [item for data in calls for item in data.get("portrait", data.get("targets", []))]
    assert direct["id"] in [item["id"] for item in contexts]
    assert hypothesis["id"] not in [item["id"] for item in contexts]


def test_scenario_change_fences_pending_answer(client, monkeypatch):
    session = start(client, "argument")["id"]
    entered, release = Event(), Event()
    original = FixtureInterview.run

    def slow(self, role, data):
        if role == "companion":
            entered.set()
            assert release.wait(10)
        return original(self, role, data)

    monkeypatch.setattr(FixtureInterview, "run", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(send, client, session, "Первое основание.")
        assert entered.wait(10)
        try:
            current = client.get(f"/api/interviews/{session}").json()
            changed = client.post(f"/api/interviews/{session}/scenario", json={
                "request_key": key(), "version": current["session"]["version"], "scenario": "debate", "goal": "Новая тема"})
            assert changed.status_code == 200
        finally:
            release.set()
        assert task.result(timeout=10).status_code == 409
    result = client.get(f"/api/interviews/{session}").json()
    assert result["session"]["scenario"] == "debate"
    assert [m["role"] for m in result["messages"]] == ["user"]
    assert result["operations"][-1]["error_code"] == "interview_scenario_changed"


def test_free_and_private_scenarios_do_not_call_openai(db, stub):
    class ForbiddenTransport:
        def respond(self, *args, **kwargs):
            raise AssertionError("External requests are not approved for stage 09.1")

    app = create_app(db.settings, stub, OpenAIInterview(ForbiddenTransport()))
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        for mode, scenario in (("free", "general"), ("free", "argument"), ("private", "debate")):
            session = start(client, scenario, mode=mode)["id"]
            assert send(client, session, "Вымышленная реплика.", private=mode == "private").status_code == 200


def test_migration_009_preserves_free_conversation(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in range(1, 10):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        owner = conn.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
        session = uuid4()
        conn.execute("INSERT INTO dialogs (id,owner_id,title,purpose) VALUES (%s,%s,'Тест','interview')", (session, owner))
        conn.execute("""INSERT INTO interview_sessions (id,owner_id,mode,use_portrait,goal,opening,status)
                        VALUES (%s,%s,'free',false,'Прежняя цель','Начало','paused')""", (session, owner))
    migrate(db)
    with db.connect() as conn:
        row = conn.execute("SELECT scenario,goal,status FROM interview_sessions WHERE id=%s", (session,)).fetchone()
        assert row == {"scenario": "general", "goal": "Прежняя цель", "status": "paused"}
        event = conn.execute("SELECT scenario,goal FROM interview_scenario_events WHERE session_id=%s", (session,)).fetchone()
        assert event == {"scenario": "general", "goal": "Прежняя цель"}
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
