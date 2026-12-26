import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import httpx
import openai
from pydantic import SecretStr
from psycopg.types.json import Jsonb

from app import ai_usage, corrected_essay_pilot as pilot, essay_pilot as essay
from app.errors import Problem
from test_essay_pilot import sdk, valid_draft


class SubstituteTransport(pilot.OpenAIResponses):
    """The SDK is patched by the fixture; mark its output as synthetic."""


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")


@pytest.fixture
def approved(db, tmp_path, monkeypatch):
    monkeypatch.setattr(essay, "ROOT", tmp_path / "repository")
    def private(path):
        path.mkdir()
        (path / "INCOMPLETE").touch()
    monkeypatch.setattr(pilot, "private_directory", private)
    directory = tmp_path / "corrected"
    pilot.draft_files(directory)
    plan = pilot.prepare()
    save(directory / "policy.json", dict(plan["manifest"]["policy"], enabled=True))
    save(directory / "approval.json", {"approved": True, "manifest_sha256": plan["manifest_sha256"],
                                       "approved_at": datetime.now(timezone.utc).isoformat()})
    return db.settings.model_copy(update={"openai_api_key": SecretStr("fake-not-sent")}), directory


def ledger(settings):
    with ai_usage.Database(settings).connect() as conn:
        return conn.execute("SELECT * FROM ai_usage ORDER BY created_at, id").fetchall()


def test_plan_single_exact_request_and_budget(monkeypatch):
    monkeypatch.setattr("openai.OpenAI", lambda **_: pytest.fail("No network during preparation"))
    plan = pilot.prepare()
    m = plan["manifest"]
    r = m["request"]
    assert m["request_count"] == 1 and m["mode"] == "moderate" and not m["policy"]["enabled"]
    assert m["policy"]["max_requests"] == 1 and Decimal(r["reserve_usd"]) <= Decimal("1")
    assert r["sha256"] == ai_usage.payload_digest("reading_pilot", pilot.MODEL, r["payload"], 2048)
    assert json.loads(r["payload"]["turns"][0]["content"])["context"] == [essay.CONTEXT]
    assert r["payload"]["format"]["schema"]["$defs"]["Note"]["properties"]["chunk_id"]["enum"] == list(essay.CHUNK_IDS)
    monkeypatch.setattr(pilot, "BUDGET", Decimal("0.000001"))
    with pytest.raises(Problem, match="ai_budget"):
        pilot.prepare()


@pytest.mark.parametrize("change", ["confirm", "approval", "plan", "policy", "expired", "key"])
def test_requires_exact_approval(approved, monkeypatch, change):
    settings, directory = approved
    calls = sdk(monkeypatch)
    confirmed = True
    if change == "confirm":
        confirmed = False
    elif change == "approval":
        save(directory / "approval.json", {"approved": False})
    elif change == "plan":
        save(directory / "plan.json", {})
    elif change == "policy":
        save(directory / "policy.json", pilot.prepare()["manifest"]["policy"])
    elif change == "expired":
        monkeypatch.setattr(pilot, "EXPIRES", "2000-01-01T00:00:00Z")
    elif change == "key":
        settings = settings.model_copy(update={"openai_api_key": SecretStr("")})
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=confirmed)
    assert calls == [] and ledger(settings) == []


@pytest.mark.parametrize("failure,request_status,validation", [
    (None, "succeeded", "passed"), ("missing_personal_chunk", "succeeded", "failed"),
    ("timeout", "unknown", "not_checked")])
def test_one_call_and_no_retry(approved, monkeypatch, failure, request_status, validation):
    settings, directory = approved
    calls = sdk(monkeypatch, failure=failure)
    result = pilot.execute(settings, directory, confirmed=True, transport_factory=SubstituteTransport)
    row, = ledger(settings)
    assert len(calls) == 1 and row["status"] == request_status
    assert result["transport"] == "substitute" and result["request_status"] == request_status
    assert result["validation"]["status"] == validation
    inspected = pilot.inspect_result(directory)
    assert (inspected["answer"] is None) == (request_status == "unknown")
    assert json.loads((directory / "policy.json").read_text(encoding="utf-8"))["enabled"] is False
    if request_status == "unknown":
        assert row["accounted_usd"] == row["reserved_usd"]
        ai_usage.reconcile(ai_usage.Database(settings), row["id"], 100, 50, 0)
        assert ledger(settings)[0]["status"] == "succeeded"
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=True)
    save(directory / "policy.json", dict(pilot.prepare()["manifest"]["policy"], enabled=True))
    with pytest.raises(Problem, match="ai_retry"):
        pilot.execute(settings, directory, confirmed=True)
    assert len(calls) == 1


def test_parallel_runner_and_revoked_approval(approved, monkeypatch):
    settings, directory = approved
    calls = sdk(monkeypatch)
    with ai_usage.Database(settings).connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(11011204, hashtext(current_schema()))")
        with pytest.raises(Problem, match="ai_retry"):
            pilot.execute(settings, directory, confirmed=True)
    original = ai_usage.load_policy
    count = 0
    def revoke(settings):
        nonlocal count
        count += 1
        result = original(settings)
        if count == 3:
            save(directory / "approval.json", {"approved": False})
        return result
    monkeypatch.setattr(ai_usage, "load_policy", revoke)
    result = pilot.execute(settings, directory, confirmed=True, transport_factory=SubstituteTransport)
    assert result["status"] == "stopped" and calls == []
    assert ledger(settings)[0]["status"] == "cancelled"


def test_provider_rejection_never_retried(approved, monkeypatch):
    settings, directory = approved
    calls = []

    class Rejected:
        def __init__(self, **options):
            assert options["max_retries"] == 0
            self.responses = self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def create(self, **fields):
            calls.append(fields)
            response = httpx.Response(400, request=httpx.Request("POST", "https://api.openai.com/v1/responses"))
            raise openai.BadRequestError("test rejection", response=response, body={})

    monkeypatch.setattr("openai.OpenAI", Rejected)
    result = pilot.execute(settings, directory, confirmed=True, transport_factory=SubstituteTransport)
    assert len(calls) == 1 and result["error_code"] == "llm_rejected"
    assert result["request_status"] == "unknown" and result["validation"]["status"] == "not_checked"
    assert ledger(settings)[0]["accounted_usd"] == ledger(settings)[0]["reserved_usd"]
    assert not json.loads((directory / "policy.json").read_text(encoding="utf-8"))["enabled"]


@pytest.mark.parametrize("change", ["missing", "foreign", "stale"])
def test_strict_sources(change):
    draft = valid_draft("moderate")
    if change == "missing":
        draft["notes"][-1]["chunk_id"] = None
    elif change == "foreign":
        draft["notes"][-1]["chunk_id"] = "00000000-0000-4000-8000-000000000000"
    else:
        draft["notes"][-1]["context_version"] = 2
    with pytest.raises(Problem, match="reading_invalid"):
        essay.validate_draft(json.dumps(draft), "moderate")


def test_review_and_history_preserved(approved, monkeypatch):
    settings, directory = approved
    owner = uuid4()
    old_usage_id = uuid4()
    with ai_usage.Database(settings).connect() as conn:
        conn.execute("INSERT INTO users (id,username) VALUES (%s,'historical-test')", (owner,))
        conn.execute("""INSERT INTO essay_quality_reviews
            (id,owner_id,manifest_sha256,metadata,neutral_answer,moderate_answer,answer_hashes,evaluation)
            VALUES (%s,%s,'historical',%s,'old-neutral','old-moderate',%s,%s)""",
            (uuid4(), owner, Jsonb({"original": True}), Jsonb({"hash": "old"}), Jsonb({"decision": "revise"})))
        conn.execute("""INSERT INTO ai_usage (id,pilot_id,operation,model,policy_version,price_version,
            payload_hash,status,reserved_usd,accounted_usd)
            VALUES (%s,'reading-12-2-v1','reading_pilot','gpt-6-luna','old','old','old','succeeded',0.01,0.002034)""",
            (old_usage_id,))
    calls = sdk(monkeypatch)
    result = pilot.execute(settings, directory, confirmed=True, transport_factory=SubstituteTransport)
    assert result["status"] == "succeeded" and len(calls) == 1
    inspected = pilot.inspect_result(directory)
    draft = directory / "evaluation-draft.json"
    save(draft, {"manifest_sha256": inspected["plan"]["manifest_sha256"],
                 "answer_sha256": result["answer_sha256"],
                 "rating": {"usefulness": 2, "coherence": 2, "facts": "pass", "references": "pass",
                            "quotes": "pass", "interpretations": "pass", "context": "pass",
                            "comments": "Проверены источники.", "fragments": [essay.CHUNK_IDS[0]]},
                 "differences": "Акцент на риске.", "decision": "accept_research"})
    target = pilot.save_review(directory, draft)
    assert json.loads(target.read_text(encoding="utf-8"))["origin"] == "substitute"
    with pytest.raises(Problem, match="quality_conflict"):
        pilot.save_review(directory, draft)
    pilot.save_review(directory, draft, replace=True)
    with ai_usage.Database(settings).connect() as conn:
        row = conn.execute("SELECT * FROM essay_quality_reviews WHERE owner_id=%s", (owner,)).fetchone()
        assert row["neutral_answer"] == "old-neutral" and row["evaluation"] == {"decision": "revise"}
    rows = ledger(settings)
    assert len(rows) == 2
    assert next(r for r in rows if r["id"] == old_usage_id)["accounted_usd"] == Decimal("0.002034")
