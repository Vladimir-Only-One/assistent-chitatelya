from uuid import UUID, uuid4
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

import pytest
from pydantic import SecretStr

from app import ai_usage, full_reading as full, jobs, reading
from app.errors import Problem
from app.full_reading_transport import FixtureTransport
from test_work_analysis import ready_book
from test_personalized_reading import item


def setup(client, db):
    path = ready_book(client, db)
    owner = None
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
    return path, UUID(path.rsplit("/", 1)[1]), owner


def preview(client, path, **extra):
    r = client.post(path + "/full-readings/preview", json={"goal": "Выбор и ответственность", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def launch(client, path, p, execution="fixture", key=None):
    return client.post(path + "/full-readings/" + p["id"] + "/launch", json={
        "digest": p["digest"], "request_key": str(key or uuid4()), "confirmed": True, "execution": execution})


def finish(db, transport=None):
    claim = jobs.claim_job(db)
    assert claim["type"] == "essay"
    full.process(db, claim, transport)
    return claim


def test_coverage_versions_comparison_and_deletion(client, db):
    path, book, owner = setup(client, db)
    person = item(client, "Выбор требует ответственности")
    hidden = item(client, "Выбор гипотезы", origin="hypothesis",
                  sources=[{"kind": "manual", "text": "Вымышленное основание"}])
    p = preview(client, path)
    assert p["external_enabled"] is False
    assert [i["id"] for i in p["snapshot"]["context"]] == [person["id"]]
    assert hidden["id"] not in str(p["snapshot"])
    parts = p["snapshot"]["parts"]
    assert [s["part"] for s in p["snapshot"]["steps"] if s["kind"] == "part"] == list(range(len(parts)))
    assert launch(client, path, p, "live").status_code == 503
    key = uuid4()
    first = launch(client, path, p, key=key)
    assert first.status_code == 202, first.text
    essay1 = first.json()["essay_id"]
    assert launch(client, path, p, key=key).json()["essay_id"] == essay1
    finish(db)
    one = client.get(path + "/readings/" + essay1).json()
    assert one["status"] == "ready" and one["result"]["notes"]
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM full_reading_steps WHERE plan_id=%s ORDER BY position", (p["id"],)).fetchall()
        assert all(r["state"] == "done" for r in rows)
        assert conn.execute("SELECT count(*) n FROM ai_usage").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) n FROM work_chunks WHERE analysis IS NOT NULL AND embedding IS NOT NULL").fetchone()["n"] == len(parts)
    assert client.patch("/api/portrait/" + person["id"], json={"version": 1, "content": "Выбор допускает сомнение"}).status_code == 200
    p2 = preview(client, path, source_essay_id=essay1, style="literary")
    second = launch(client, path, p2)
    assert second.status_code == 202, (second.text, p2["snapshot"]["blockers"])
    essay2 = second.json()["essay_id"]
    finish(db)
    two = client.get(path + "/readings/" + essay2).json()
    assert two["context"][0]["version"] == 2 and two["source_essay_id"] == essay1
    assert client.get(path + "/readings/" + essay1).json()["result"] == one["result"]
    comparison = client.get(path + "/reading-comparison", params={"left": essay1, "right": essay2})
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["context_comparison"]
    with db.connect() as conn:
        assert reading.contexts(conn, owner, UUID(essay1))[0]["version"] == 1
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
        with pytest.raises(Problem, match="not_found"):
            full.plan_row(conn, other, UUID(p["id"]))
        with pytest.raises(Problem, match="not_found"):
            reading.row_for(conn, other, book, UUID(essay1))
    assert client.delete("/api/portrait/" + person["id"] + "?version=2").status_code == 204
    assert client.get(path + "/readings/" + essay1).status_code == 404
    assert client.get(path + "/full-readings/" + p2["id"]).status_code == 404


def test_stale_revoke_pause_resume(client, db):
    path, book, owner = setup(client, db)
    person = item(client, "Выбор требует ответственности")
    stale = preview(client, path)
    assert client.patch("/api/portrait/" + person["id"], json={"version": 1, "content": "Выбор изменился"}).status_code == 200
    assert launch(client, path, stale).status_code == 409
    p = preview(client, path)
    essay = launch(client, path, p).json()["essay_id"]
    class Pause(FixtureTransport):
        calls = 0
        def call(self, kind, payload, **kw):
            self.calls += 1
            if self.calls == 2:
                full.control(db, owner, UUID(p["id"]), "pause")
            return super().call(kind, payload, **kw)
    finish(db, Pause())
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) n FROM full_reading_steps WHERE plan_id=%s AND state='done'", (p["id"],)).fetchone()["n"] == 1
    assert client.post(path + "/full-readings/" + p["id"] + "/resume").status_code == 200
    finish(db)
    assert client.get(path + "/readings/" + essay).json()["status"] == "ready"
    p2 = preview(client, path)
    launch(client, path, p2)
    assert client.post(path + "/full-readings/" + p2["id"] + "/revoke").status_code == 200
    assert client.get(path + "/full-readings/" + p2["id"]).status_code == 404
    assert jobs.claim_job(db) is None


def test_unknown_no_retry_and_bad_source(client, db, monkeypatch):
    path, book, owner = setup(client, db)
    p = preview(client, path)
    monkeypatch.setattr(full, "live_approval", lambda *args: True)
    assert launch(client, path, p, "live").status_code == 202
    class Unknown:
        def call(self, *args, **kwargs):
            raise Problem("ai_usage_unknown")
    claim = jobs.claim_job(db)
    with pytest.raises(Problem, match="ai_usage_unknown"):
        full.process(db, claim, Unknown())
    reading.fail(db, claim, "ai_usage_unknown")
    state = client.get(path + "/full-readings/" + p["id"]).json()
    assert state["state"] == "unknown" and state["uncertain"] == 1
    assert client.post(path + "/full-readings/" + p["id"] + "/resume").status_code == 503
    p2 = preview(client, path)
    launch(client, path, p2)
    class Bad(FixtureTransport):
        def call(self, kind, payload, **kw):
            value = super().call(kind, payload, **kw)
            value["claims"][0]["quote"] = "Несуществующая цитата"
            return value
    claim = jobs.claim_job(db)
    with pytest.raises(Problem, match="reading_invalid"):
        full.process(db, claim, Bad())
    reading.fail(db, claim, "reading_invalid")
    assert client.get(path + "/full-readings/" + p2["id"]).json()["state"] == "failed"


def test_separate_discussion_consent_and_history(client, db):
    path, book, owner = setup(client, db)
    p = preview(client, path)
    essay = launch(client, path, p).json()["essay_id"]
    finish(db)
    base = path + "/reading-discussions"
    body = {"essay_id": essay, "paragraph": 0, "question": "Я не согласен с этим выводом."}
    r = client.post(base + "/preview", json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    assert client.post(base + "/" + d["id"] + "/confirm", json={"digest": d["digest"], "confirmed": False}).status_code == 422
    assert client.post(base + "/" + d["id"] + "/confirm", json={"digest": d["digest"], "confirmed": True, "execution": "live"}).status_code == 503
    reply = client.post(base + "/" + d["id"] + "/confirm", json={"digest": d["digest"], "confirmed": True})
    assert reply.status_code == 200, reply.text
    assert client.post(base + "/" + d["id"] + "/confirm", json={"digest": d["digest"], "confirmed": True}).status_code == 409
    d2 = client.post(base + "/preview", json=body | {"thread_id": d["thread_id"], "question": "Какие есть основания?"}).json()
    assert len(d2["snapshot"]["history"]) == 1
    assert client.delete(path + "/readings/" + essay).status_code == 204
    assert client.get(base + "/essay/" + essay).status_code == 404


def test_changed_book_blocks_launch(client, db):
    path, book, owner = setup(client, db)
    p = preview(client, path)
    with db.connect() as conn:
        conn.execute("UPDATE books SET version=version+1 WHERE owner_id=%s AND id=%s", (owner, book))
    assert launch(client, path, p).status_code == 409
    assert jobs.claim_job(db) is None


def test_revoke_stops_jobs_when_deletion_journal_is_unavailable(client, db, monkeypatch):
    from app import privacy_journal
    from app.local_errors import OperationError
    path, book, owner = setup(client, db)
    p = preview(client, path)
    launch(client, path, p)
    def unavailable(*args, **kwargs):
        raise OperationError("Fixture journal unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(privacy_journal, "journal", unavailable)
        result = full.control(db, owner, UUID(p["id"]), "revoke")
        assert result["cleanup_pending"] is True
        assert jobs.claim_job(db) is None
        with db.connect() as conn:
            assert full.plan_row(conn, owner, UUID(p["id"]))["state"] == "revoked"
    full.purge(db)
    assert client.get(path + "/full-readings/" + p["id"]).status_code == 404


def test_metered_scope_budget_and_uncertain_outcome(db, tmp_path):
    stamp = "a" * 64
    book = uuid4()
    policy = {"version": "fixture-14", "pilot_id": "full-reading-test", "enabled": True,
              "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
              "budget_usd": "1", "max_requests": 2, "permissions": [{
                  "operation": "full_reading", "model": full.MODEL, "max_input_tokens": 16000,
                  "max_output_tokens": 50000, "max_cost_usd": "0.1", "payload_hashes": [stamp]}]}
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy), encoding="utf-8")
    settings = db.settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": path,
                                             "openai_api_key": SecretStr("fixture-only")})
    calls = []
    def send():
        calls.append(True)
        return "fixture"
    def call():
        return ai_usage.metered_call(settings, "full_reading", full.MODEL, {"step": 1}, 1024,
                                     send, lambda _: (full.MODEL, 20, 10, 0))
    with pytest.raises(Problem, match="ai_policy"):
        call()
    def revoked():
        raise Problem("ai_policy")
    with ai_usage.full_reading_scope(stamp, revoked, book, 0), pytest.raises(Problem, match="ai_policy"):
        call()
    assert not calls
    path.write_text(json.dumps(policy | {"budget_usd": "0.000000001"}), encoding="utf-8")
    with ai_usage.full_reading_scope(stamp, lambda: None, book, 0), pytest.raises(Problem, match="ai_budget"):
        call()
    path.write_text(json.dumps(policy), encoding="utf-8")
    with ai_usage.full_reading_scope(stamp, lambda: None, book, 0):
        assert call() == "fixture"
        with pytest.raises(Problem, match="ai_retry"):
            call()
    def timeout():
        raise TimeoutError()
    with ai_usage.full_reading_scope(stamp, lambda: None, book, 1), pytest.raises(TimeoutError):
        ai_usage.metered_call(settings, "full_reading", full.MODEL, {"step": 2}, 1024,
                              timeout, lambda _: (full.MODEL, 0, 0, 0))
    with db.connect() as conn:
        states = {r["status"] for r in conn.execute("SELECT status FROM ai_usage")}
        row = conn.execute("SELECT scope_digest,scope_book_id,scope_step FROM ai_usage WHERE status='succeeded'").fetchone()
        assert row == {"scope_digest": stamp, "scope_book_id": book, "scope_step": 0}
        assert conn.execute("SELECT estimated_usage_usd FROM ai_usage WHERE status='succeeded'").fetchone()[
            "estimated_usage_usd"] == Decimal("0.000007")
    assert states == {"cancelled", "succeeded", "unknown"}


def test_live_approval_requires_separate_privacy_and_budget_decision(client, db, tmp_path):
    path, book, owner = setup(client, db)
    p = preview(client, path)
    with db.connect() as conn:
        row = full.plan_row(conn, owner, UUID(p["id"]))
    expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    policy_path, approval_path = tmp_path / "policy.json", tmp_path / "approval.json"
    policy = {"version": "fixture", "pilot_id": "full-reading-test", "enabled": True, "expires_at": expiry,
              "budget_usd": "0.9", "max_requests": len(p["snapshot"]["steps"]), "permissions": [{
                  "operation": "full_reading", "model": full.MODEL, "max_input_tokens": 16000,
                  "max_output_tokens": 50000, "max_cost_usd": "0.1", "payload_hashes": [p["digest"]]}]}
    approval = {"version": "full-reading-approval-1", "plan_digest": p["digest"], "owner": str(owner),
                "model": full.MODEL, "expires_at": expiry, "budget_usd": "1", "rights_confirmed": True,
                "categories_confirmed": True, "retention_reviewed": True, "project_settings_reviewed": True,
                "privacy_change_approved": True, "privacy_decision_reference": "fictional decision",
                "retention_notes": "fictional project review"}
    policy_path.write_text(json.dumps(policy), encoding="utf-8")
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    settings = db.settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": policy_path,
                    "full_reading_approval_file": approval_path, "openai_api_key": SecretStr("fixture-only")})
    assert full.live_approval(settings, row).plan_digest == p["digest"]
    for changed in ({"privacy_change_approved": False}, {"budget_usd": "0.001"}, {"plan_digest": "0" * 64},
                    {"project_settings_reviewed": False}, {"expires_at": "2000-01-01T00:00:00Z"}):
        approval_path.write_text(json.dumps(approval | changed), encoding="utf-8")
        with pytest.raises(Problem, match="ai_policy"):
            full.live_approval(settings, row)
