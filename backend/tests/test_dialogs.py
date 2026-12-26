from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.db import migrate
from app.errors import Problem
from app.llm import Completion
from app.main import create_app, local_profile

from conftest import ORIGIN

pytestmark = pytest.mark.postgres


def open_dialog(client):
    response = client.post("/api/dialogs", json={"title": "Пробный диалог"})
    assert response.status_code == 201
    return f"/api/dialogs/{response.json()['id']}"


def message(content="Придумай имя роботу", **fields):
    return {"request_key": str(uuid4()), "content": content, **fields}


def test_migration_restart_and_usage(client, db, stub):
    identity = client.get("/api/profile").json()["id"]
    path = open_dialog(client) + "/messages"
    payload = message()
    saved = client.post(path, json=payload)
    assert saved.status_code == 200, saved.text
    history = saved.json()
    assert [entry["role"] for entry in history["messages"]] == ["user", "assistant"]
    operation = history["operations"][0]
    assert operation["model"] == "model-fixture"
    assert operation["input_tokens"] == 12 and operation["output_tokens"] == 4 and operation["total_tokens"] == 16
    assert isinstance(operation["duration_ms"], int)
    assert operation["correlation_id"] == saved.headers["X-Correlation-ID"]
    assert client.post(path, json=payload).json() == history
    assert client.post(path, json={**payload, "content": "Другой вопрос"}).status_code == 409
    migrate(db)
    resumed = TestClient(create_app(db.settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert resumed.get("/api/profile").json()["id"] == identity
    assert resumed.get(path).json() == history
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 1
    assert len(stub.calls) == 1


def test_error_retry_and_missing_usage(client, stub):
    stub.error = Problem("llm_timeout")
    path = open_dialog(client) + "/messages"
    payload = message()
    failed = client.post(path, json=payload)
    assert failed.status_code == 504
    error = failed.json()["error"]
    assert error["code"] == "llm_timeout"
    assert client.post(path, json=payload).status_code == 504
    assert len(stub.calls) == 1
    assert [m["role"] for m in client.get(path).json()["messages"]] == ["user"]
    stub.error = None
    stub.result = Completion("Искра", "model-fixture")
    retry = {"request_key": str(uuid4()), "retry_of": error["operation"]["id"]}
    response = client.post(path, json=retry)
    assert response.status_code == 200, response.text
    history = response.json()
    assert len(history["messages"]) == len(history["operations"]) == 2
    assert history["operations"][1]["retry_of"] == error["operation"]["id"]
    assert history["operations"][1]["total_tokens"] is None
    assert len(stub.calls) == 2
    assert client.post(path, json={**retry, "request_key": str(uuid4())}).status_code == 409


def test_configuration_absent_without_provider_call(db):
    client = TestClient(create_app(db.settings.model_copy(update={"chat_provider": "openai"})), base_url=ORIGIN, headers={"Origin": ORIGIN})
    ready = client.get("/api/ready")
    assert ready.json() == {"ready": True, "database": True, "schema": True, "worker": False, "llm_configured": False}
    path = open_dialog(client) + "/messages"
    failure = client.post(path, json=message())
    assert failure.status_code == 503
    assert failure.json()["error"]["code"] == "llm_not_configured"
    assert len(client.get(path).json()["messages"]) == 1


def test_usage_saved_for_incomplete_response_without_assistant_message(client, stub):
    stub.result = Completion("", "returned-fixture-model", 21, 6, 27, "llm_rejected")
    path = open_dialog(client) + "/messages"
    response = client.post(path, json=message())
    assert response.status_code == 502
    history = client.get(path).json()
    assert len(history["messages"]) == 1
    assert history["operations"][0]["model"] == "returned-fixture-model"
    assert history["operations"][0]["total_tokens"] == 27


def test_ownership_and_no_client_profile_switch(client, db, stub):
    mine = open_dialog(client)
    me = client.get("/api/profile").json()["id"]
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users (username) VALUES ('other-test') RETURNING id").fetchone()["id"]

    valid_job = {"type": "demo", "text": "Чайник летит", "request_key": str(uuid4())}
    assert client.post('/api/jobs', json={**valid_job, "owner_id": str(other)}).status_code == 422
    assert client.post(mine + '/messages', json={**message(), "owner_id": str(other)}).status_code == 422
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other}
    other_client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    theirs = open_dialog(other_client)
    job = other_client.post("/api/jobs", json=valid_job).json()
    assert other_client.get(mine + "/messages").status_code == 404
    assert family_of_routes(client, theirs) == [404, 404, 404]
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 404
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 404
    assert client.get("/api/jobs").json() == []
    assert client.get(f"/api/profile?owner_id={other}", headers={"X-Owner-ID": str(other)}).json()["id"] == me
    assert client.delete(mine).status_code == 204
    assert other_client.get(theirs + "/messages").status_code == 200


def family_of_routes(client, path):
    return [client.get(path + "/messages").status_code, client.post(path + "/messages", json=message()).status_code,
            client.delete(path).status_code]


def test_duplicate_while_pending_and_delete_neutralizes_generation(client, db, stub, monkeypatch):
    started, release = Event(), Event()
    original = stub.answer

    def slow_answer(turns):
        started.set()
        assert release.wait(8)
        return original(turns)

    monkeypatch.setattr(stub, "answer", slow_answer)
    dialog = open_dialog(client)
    path = dialog + "/messages"
    payload = message()
    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(client.post, path, json=payload)
        try:
            assert started.wait(5)
            replay = client.post(path, json=payload)
            assert replay.status_code == 202
            assert replay.json()["operations"][0]["status"] == "pending"
            assert client.delete(dialog).status_code == 204
        finally:
            release.set()
        assert active.result(timeout=5).status_code == 404
    assert client.get(path).status_code == 404
    with db.connect() as conn:
        for table in ("dialogs", "messages", "llm_operations"):
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0
    assert len(stub.calls) == 1


def test_bounded_context_excludes_other_dialogs_and_limits_calls(client, stub):
    first = open_dialog(client) + "/messages"
    second = open_dialog(client) + "/messages"
    assert client.post(first, json=message("Первый вопрос")).status_code == 200
    assert client.post(second, json=message("Отдельный диалог")).status_code == 200
    assert client.post(first, json=message("Продолжение")).status_code == 200
    assert stub.calls[-1] == [{"role": "user", "content": "Первый вопрос"},
                              {"role": "assistant", "content": "Вымышленный ответ"},
                              {"role": "user", "content": "Продолжение"}]
    assert client.post(first, json=message("x" * 1001)).status_code == 422
    for _ in range(5):
        assert client.post(first, json=message()).status_code == 200
    assert client.post(first, json=message()).status_code == 429
    assert len(stub.calls) == 8


def test_concurrent_operations_are_limited_per_owner(client, stub, monkeypatch):
    entered, release = Barrier(3, timeout=8), Event()
    original = stub.answer

    def wait_for_release(turns):
        entered.wait()
        assert release.wait(8)
        return original(turns)

    monkeypatch.setattr(stub, "answer", wait_for_release)
    paths = [open_dialog(client) + "/messages" for _ in range(3)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        active = [pool.submit(client.post, path, json=message()) for path in paths[:2]]
        try:
            entered.wait()
            assert client.post(paths[2], json=message()).status_code == 429
            assert client.get(paths[2]).json()["messages"] == []
        finally:
            release.set()
        assert [response.result(timeout=5).status_code for response in active] == [200, 200]
