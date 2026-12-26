from uuid import UUID, uuid4

import openai
import pytest

from app import books, consented_reading as consent, jobs, reading, reading_privacy as privacy, work_analysis
from app.dependencies import local_profile
from app.errors import Problem
from app.main import create_app
from app.reading_contracts import NewReading
from fastapi.testclient import TestClient
from conftest import ORIGIN
from test_reading_privacy import setup_preview, prepare, confirm


def fixture_ready(client, db, monkeypatch):
    monkeypatch.setattr(openai, "OpenAI", lambda **_: pytest.fail("No external requests"))
    sources, portrait, body = setup_preview(client)
    source = next(s for s in sources if s["kind"] == "book")
    endpoint = f"/api/reading-consent/sources/{source['id']}/prepare-book"
    assert client.post(endpoint).json()["status"] == "queued"
    claim = jobs.claim_job(db)
    assert claim["type"] == "book"
    books.process(db, claim)
    assert client.post(endpoint).json()["status"] == "queued"
    claim = jobs.claim_job(db)
    assert claim["type"] == "work"
    work_analysis.process(db, claim)
    fixture = client.post(endpoint).json()
    assert fixture["status"] == "ready"
    return source, portrait, body, fixture


def confirmed(client, body):
    p = prepare(client, body)
    assert confirm(client, p).status_code == 200
    return p


def launch(client, p, key=None):
    return client.post(f"/api/reading-consent/previews/{p['id']}/launch",
                       json={"digest": p["digest"], "request_key": str(key or uuid4())})


def test_full_cycle_replay_history_and_cleanup(client, db, monkeypatch):
    source, portrait, body, fixture = fixture_ready(client, db, monkeypatch)
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
    old = reading.create(db, owner, UUID(fixture["book_id"]),
                         NewReading(run_id=fixture["run_id"], request_key=uuid4()))
    reading.process(db, jobs.claim_job(db))
    old_url = f"/api/books/{fixture['book_id']}/readings/{old['id']}"
    old_result = client.get(old_url).json()["result"]
    p = confirmed(client, body)
    key = uuid4()
    response = launch(client, p, key)
    assert response.status_code == 202, response.text
    run = response.json()
    assert run["book_id"] == fixture["book_id"] and run["status"] == "queued"
    assert launch(client, p, key).json()["id"] == run["id"]
    assert launch(client, p).status_code == 409
    p2 = confirmed(client, body)
    assert launch(client, p2, key).status_code == 409
    claim = jobs.claim_job(db)
    reading.process(db, claim)
    url = "/api/reading-consent/runs/" + run["id"]
    saved = client.get(url).json()
    assert saved["status"] == "ready" and saved["preview_id"] == p["id"]
    assert saved["context"][0]["id"] == portrait["id"]
    assert saved["context"][0]["version"] == 1
    assert any(n["kind"] == "personal" and n["chunk_id"] for n in saved["result"]["notes"])
    assert all(f["chunk_id"] for f in saved["fragment_map"])
    text = " ".join(p["text"] for p in saved["result"]["paragraphs"])
    assert privacy.BOOK["fragments"][0] in text and privacy.BOOK["fragments"][1] in text
    assert privacy.BOOK["fragments"][2] not in text
    assert client.post(f"/api/reading-consent/previews/{p['id']}/revoke").status_code == 204
    assert client.post(f"/api/reading-consent/sources/{portrait['id']}/revise").status_code == 200
    assert client.get(url).json() == saved
    assert client.get(old_url).json()["result"] == old_result
    assert client.get(f"/api/books/{fixture['book_id']}/readings/{run['id']}").json()["result"] == saved["result"]
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) n FROM ai_usage").fetchone()["n"] == 0
    assert client.delete(f"/api/reading-consent/sources/{portrait['id']}").status_code == 200
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("reason", ["revoked", "expired", "changed"])
def test_invalid_before_launch_and_worker(client, db, monkeypatch, reason):
    _, portrait, body, _ = fixture_ready(client, db, monkeypatch)
    p = confirmed(client, body)
    unlaunched = confirmed(client, body)
    run = launch(client, p).json()
    if reason == "revoked":
        client.post(f"/api/reading-consent/previews/{p['id']}/revoke")
        client.post(f"/api/reading-consent/previews/{unlaunched['id']}/revoke")
    elif reason == "changed":
        client.post(f"/api/reading-consent/sources/{portrait['id']}/revise")
    else:
        with db.connect() as conn:
            conn.execute("UPDATE reading_privacy_previews SET expires_at=now()-interval '1 second' WHERE id=ANY(%s::uuid[])",
                         ([p["id"], unlaunched["id"]],))
    assert launch(client, p).status_code == 409
    assert launch(client, unlaunched).status_code == 409
    claim = jobs.claim_job(db)
    with pytest.raises(Problem) as failure:
        reading.process(db, claim)
    reading.fail(db, claim, failure.value.code)
    saved = client.get("/api/reading-consent/runs/" + run["id"]).json()
    assert saved["status"] == "failed" and saved["result"] is None


def test_revoke_during_generation_and_lost_lease(client, db, monkeypatch):
    _, _, body, _ = fixture_ready(client, db, monkeypatch)
    p = confirmed(client, body)
    run = launch(client, p).json()
    claim = jobs.claim_job(db)
    generate = consent.FixtureReading.generate
    def revoke_during(self, material, revision):
        draft = generate(self, material, revision)
        assert client.post(f"/api/reading-consent/previews/{p['id']}/revoke").status_code == 204
        return draft
    with monkeypatch.context() as patch:
        patch.setattr(consent.FixtureReading, "generate", revoke_during)
        with pytest.raises(Problem) as failure:
            reading.process(db, claim)
    reading.fail(db, claim, failure.value.code)
    assert client.get("/api/reading-consent/runs/" + run["id"]).json()["result"] is None

    p = confirmed(client, body)
    run = launch(client, p).json()
    old = jobs.claim_job(db)
    def lose_lease(self, material, revision):
        draft = generate(self, material, revision)
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET lease_expires_at=now()-interval '1 second' WHERE id=%s", (old["id"],))
        return draft
    with monkeypatch.context() as patch:
        patch.setattr(consent.FixtureReading, "generate", lose_lease)
        reading.process(db, old)
    assert client.get("/api/reading-consent/runs/" + run["id"]).json()["result"] is None
    reclaimed = jobs.claim_job(db)
    assert reclaimed["reclaimed"] and reclaimed["lease_id"] != old["lease_id"]
    reading.process(db, reclaimed)
    assert client.get("/api/reading-consent/runs/" + run["id"]).json()["status"] == "ready"


def test_validation_failure_and_owner_isolation(client, db, monkeypatch, stub):
    _, _, body, _ = fixture_ready(client, db, monkeypatch)
    p = confirmed(client, body)
    run = launch(client, p).json()
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as foreign:
        assert foreign.get("/api/reading-consent/runs/" + run["id"]).status_code == 404
        assert launch(foreign, p).status_code == 404
    claim = jobs.claim_job(db)
    def invalid(*_):
        raise Problem("reading_invalid")
    monkeypatch.setattr(consent.SourceVerifier, "verify", invalid)
    with pytest.raises(Problem, match="reading_invalid"):
        reading.process(db, claim)
    reading.fail(db, claim, "reading_invalid")
    assert client.get("/api/reading-consent/runs/" + run["id"]).json()["status"] == "failed"


def test_delete_book_cleans_consent_and_reading(client, db, monkeypatch):
    source, _, body, fixture = fixture_ready(client, db, monkeypatch)
    p = confirmed(client, body)
    run = launch(client, p).json()
    claim = jobs.claim_job(db)
    reading.process(db, claim)
    assert client.delete(f"/api/reading-consent/sources/{source['id']}").status_code == 200
    assert client.get("/api/reading-consent/runs/" + run["id"]).status_code == 404
    assert client.get(f"/api/books/{fixture['book_id']}").status_code == 404
    with db.connect() as conn:
        assert not conn.execute("SELECT 1 FROM jobs WHERE id=%s", (claim["id"],)).fetchone()
