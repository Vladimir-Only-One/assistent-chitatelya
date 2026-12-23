from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.jobs import claim_job, heartbeat, publish, save_step
from app.main import create_app
from app.worker import run_demo

from conftest import ORIGIN

pytestmark = pytest.mark.postgres


def create(client, *, fail=False):
    payload = {"type": "demo", "text": "  Раз  два \n\nТри ", "simulate_failure": fail, "request_key": str(uuid4())}
    response = client.post("/api/jobs", json=payload)
    assert response.status_code == 202, response.text
    return response.json(), payload


def get(client, job):
    response = client.get(f"/api/jobs/{job['id']}")
    assert response.status_code == 200
    return response.json()


def expire(db, job):
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = %s", (job["id"],))


def test_job_persistence_worker_readiness_and_result(client, db):
    job, payload = create(client)
    assert job["status"] == "queued" and job["result"] is None
    assert client.post("/api/jobs", json=payload).json()["id"] == job["id"]
    assert client.post("/api/jobs", json={**payload, "text": "Другая проба"}).status_code == 409
    assert not client.get("/api/ready").json()["worker"]
    worker = uuid4()
    heartbeat(db, worker)
    assert client.get("/api/ready").json()["worker"]
    claimed = claim_job(db)
    assert get(client, job)["status"] == "running"
    run_demo(db, worker, claimed)
    reopened = TestClient(create_app(db.settings), base_url=ORIGIN, headers={"Origin": ORIGIN})
    finished = get(reopened, job)
    assert finished["status"] == "succeeded" and finished["attempts"] == 1 and finished["progress"] == 3
    assert finished["result"] == {"words": 3, "lines": 2}
    assert reopened.get("/api/jobs").json() == [finished]
    assert not publish(db, claimed, {"words": 50, "lines": 50})
    assert reopened.post(f"/api/jobs/{job['id']}/retry").status_code == 409
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM job_results").fetchone()["n"] == 1
        conn.execute("UPDATE worker_heartbeats SET seen_at = clock_timestamp() - interval '1 minute'")
    assert reopened.get("/api/ready").json()["worker"] is False


def test_competing_claims_and_stale_publish(client, db):
    job, _ = create(client)
    gate = Barrier(2, timeout=5)

    def claim_together():
        gate.wait()
        return claim_job(db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        contenders = [pool.submit(claim_together) for _ in range(2)]
        results = [contender.result(timeout=8) for contender in contenders]
    assert sum(result is not None for result in results) == 1
    old = next(result for result in results if result is not None)
    assert save_step(db, old, 1, {"lines": ["Раз два", "Три"]})
    assert save_step(db, old, 2, {"lines": ["Раз два", "Три"], "line_count": 2})
    expire(db, job)
    assert not publish(db, old, {"words": 100, "lines": 100})
    new = claim_job(db)
    assert new["attempts"] == 2 and new["progress"] == 2
    assert new["lease_id"] != old["lease_id"]
    assert not publish(db, old, {"words": 100, "lines": 100})
    run_demo(db, uuid4(), new)
    assert get(client, job)["result"] == {"words": 3, "lines": 2}
    assert not publish(db, old, {"words": 100, "lines": 100})
    assert not publish(db, new, {"words": 100, "lines": 100})


def test_failure_retry_attempt_limit_and_cancel(client, db):
    job, _ = create(client, fail=True)
    worker = uuid4()
    run_demo(db, worker, claim_job(db))
    failed = get(client, job)
    assert (failed["status"], failed["error_code"], failed["progress"]) == ("failed", "demo_failure", 1)
    assert failed["result"] is None
    assert client.post(f"/api/jobs/{job['id']}/retry").json()["status"] == "queued"
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 409
    resumed = claim_job(db)
    assert resumed["progress"] == 1
    run_demo(db, worker, resumed)
    assert get(client, job)["attempts"] == 2 and get(client, job)["status"] == "succeeded"

    limited, _ = create(client)
    for attempt in range(db.settings.jobs_max_attempts):
        assert claim_job(db)["attempts"] == attempt + 1
        expire(db, limited)
    assert claim_job(db) is None
    assert get(client, limited)["error_code"] == "job_interrupted"
    assert client.post(f"/api/jobs/{limited['id']}/retry").status_code == 409

    cancelled, _ = create(client)
    active = claim_job(db)
    assert save_step(db, active, 1, {"lines": ["Раз два", "Три"]})
    cancelled = client.post(f"/api/jobs/{cancelled['id']}/cancel").json()
    assert cancelled["status"] == "cancelled" and cancelled["result"] is None
    assert not save_step(db, active, 2, {"lines": ["Раз два", "Три"], "line_count": 2})
    assert not publish(db, active, {"words": 3, "lines": 2})
    assert claim_job(db) is None


def test_queue_bounds_and_validation(client, db):
    for _ in range(db.settings.jobs_max_pending):
        create(client)
    payload = {"type": "demo", "text": "Синтетическая проба", "request_key": str(uuid4())}
    assert client.post("/api/jobs", json=payload).status_code == 429
    assert client.post("/api/jobs", json={**payload, "type": "another"}).status_code == 422
    assert client.post("/api/jobs", json={**payload, "path": "test.txt"}).status_code == 422
