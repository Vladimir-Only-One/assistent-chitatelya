import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app import ai_usage, quality_pilot as pilot
from app.errors import Problem


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def approved(db, tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path / "pilot")
    plan = pilot.prepare()
    policy_path, approval_path = tmp_path / "policy.json", tmp_path / "approval.json"
    policy = dict(plan["manifest"]["policy"], enabled=True)
    save(policy_path, policy)
    save(approval_path, {"approved": True, "manifest_sha256": plan["manifest_sha256"],
                         "approved_at": datetime.now(timezone.utc).isoformat()})
    settings = db.settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": policy_path,
                                              "openai_api_key": SecretStr("fake-not-sent")})
    return settings, policy_path, approval_path, plan


def fake_sdk(monkeypatch, *, fail=False, after=None, tier="default"):
    calls = []
    class SDK:
        def __init__(self, **options):
            assert options["max_retries"] == 0
            self.responses = SimpleNamespace(create=self.create)
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def create(self, **fields):
            calls.append(fields)
            assert fields["store"] is False
            assert fields["service_tier"] == "default"
            if fail:
                raise TimeoutError()
            if after:
                after()
            return SimpleNamespace(model=pilot.MODEL, status="completed", service_tier=tier,
                output_text="Вымышленный ответ F1.",
                usage=SimpleNamespace(input_tokens=50, output_tokens=10, total_tokens=60))
    monkeypatch.setattr("openai.OpenAI", SDK)
    return calls


def ledger(settings):
    with ai_usage.Database(settings).connect() as conn:
        return conn.execute("SELECT * FROM ai_usage ORDER BY created_at, id").fetchall()


def test_prepare_exact_pair_and_no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Preparation must not create an SDK client")
    monkeypatch.setattr("openai.OpenAI", forbidden)
    plan = pilot.prepare()
    assert plan == pilot.prepare()
    manifest = plan["manifest"]
    a, b = manifest["requests"]
    assert manifest["policy"]["enabled"] is False
    assert manifest["policy"]["max_requests"] == 2
    assert a["payload"]["instructions"] == b["payload"]["instructions"]
    x = json.loads(a["payload"]["turns"][0]["content"])
    y = json.loads(b["payload"]["turns"][0]["content"])
    assert x.pop("context") == []
    context = y.pop("context")
    assert x == y and len(context) == 1 and context[0]["content"] == pilot.CONTEXT_TEXT
    assert [c["id"] for c in x["chunks"]] == ["F1", "F2", "F3", "F4"]
    for r in (a, b):
        assert r["sha256"] == ai_usage.payload_digest("technical", pilot.MODEL, r["payload"], pilot.MAX_OUTPUT)
        assert 0 < float(r["reserve_usd"]) < 0.01


@pytest.mark.parametrize("change", ["confirm", "disabled", "approval", "hash", "policy", "key"])
def test_no_send_without_exact_approval(approved, monkeypatch, change):
    settings, policy_path, approval_path, plan = approved
    calls = fake_sdk(monkeypatch)
    confirmed = True
    if change == "confirm":
        confirmed = False
    elif change == "disabled":
        settings = settings.model_copy(update={"ai_external_enabled": False})
    elif change == "approval":
        save(approval_path, {"approved": False, "manifest_sha256": plan["manifest_sha256"],
                             "approved_at": datetime.now(timezone.utc).isoformat()})
    elif change == "hash":
        save(approval_path, {"approved": True, "manifest_sha256": "0" * 64,
                             "approved_at": datetime.now(timezone.utc).isoformat()})
    elif change == "policy":
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        policy["budget_usd"] = "2"
        save(policy_path, policy)
    elif change == "key":
        settings = settings.model_copy(update={"openai_api_key": SecretStr("")})
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, approval_path, confirmed=confirmed)
    assert calls == [] and ledger(settings) == []


def test_pair_once_and_local_results(approved, monkeypatch):
    settings, _, approval_path, _ = approved
    calls = fake_sdk(monkeypatch)
    result = pilot.execute(settings, approval_path, confirmed=True)
    assert result["status"] == "succeeded" and len(calls) == 2
    rows = ledger(settings)
    assert len(rows) == 2 and all(r["status"] == "succeeded" for r in rows)
    assert (pilot.OUTPUT / "neutral.json").exists() and (pilot.OUTPUT / "moderate.json").exists()
    with pytest.raises(Problem, match="ai_retry"):
        pilot.execute(settings, approval_path, confirmed=True)
    assert len(calls) == 2
    # Even a generic manual retry approval cannot replay a pilot request.
    ai_usage.approve_retry(ai_usage.Database(settings), rows[0]["id"])
    plan = pilot.prepare()["manifest"]
    policy, _ = ai_usage.load_policy(settings)
    constraints = {"policy": policy, "price_version": plan["price_version"],
                   "rates": {k: __import__("decimal").Decimal(v) for k, v in plan["rates_usd_per_million"].items()}}
    payload = plan["requests"][0]["payload"]
    from app.llm import OpenAIResponses
    configured = settings.model_copy(update={"openai_model": pilot.MODEL})
    with pytest.raises(Problem):
        OpenAIResponses(configured).respond(payload["turns"], payload["instructions"], pilot_once=True,
                                           pilot_constraints=constraints, service_tier="default")
    assert len(calls) == 2


def test_unknown_stops_and_keeps_reserve(approved, monkeypatch):
    settings, _, approval_path, _ = approved
    calls = fake_sdk(monkeypatch, fail=True)
    with pytest.raises(Problem, match="ai_usage_unknown"):
        pilot.execute(settings, approval_path, confirmed=True)
    row, = ledger(settings)
    assert len(calls) == 1 and row["status"] == "unknown"
    assert row["accounted_usd"] == row["reserved_usd"]
    assert not (pilot.OUTPUT / "moderate.json").exists()
    with pytest.raises(Problem, match="ai_retry"):
        pilot.execute(settings, approval_path, confirmed=True)
    assert len(calls) == 1


def test_switch_off_between_requests(approved, monkeypatch):
    settings, policy_path, approval_path, _ = approved
    def disable():
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        policy["enabled"] = False
        save(policy_path, policy)
    calls = fake_sdk(monkeypatch, after=disable)
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, approval_path, confirmed=True)
    assert len(calls) == 1 and len(ledger(settings)) == 1
    assert (pilot.OUTPUT / "neutral.json").exists()


def test_unexpected_service_tier_stops_pilot(approved, monkeypatch):
    settings, _, approval_path, _ = approved
    calls = fake_sdk(monkeypatch, tier="fast")
    with pytest.raises(Problem, match="ai_usage_unknown"):
        pilot.execute(settings, approval_path, confirmed=True)
    row, = ledger(settings)
    assert len(calls) == 1 and row["status"] == "unknown"


def test_changed_policy_or_price_cannot_broaden_approval(approved, monkeypatch):
    settings, _, _, _ = approved
    calls = fake_sdk(monkeypatch)
    plan = pilot.prepare()["manifest"]
    policy, _ = ai_usage.load_policy(settings)
    wrong = policy.model_copy(update={"budget_usd": __import__("decimal").Decimal("2")})
    payload = plan["requests"][0]["payload"]
    with pytest.raises(Problem, match="ai_policy"):
        ai_usage.metered_call(settings, "technical", pilot.MODEL, payload, 512,
            lambda: pytest.fail("must not send"), lambda _: None, pilot_once=True,
            pilot_constraints={"policy": wrong, "price_version": plan["price_version"], "rates": {}})
    assert calls == [] and ledger(settings) == []
    with pytest.raises(Problem, match="ai_policy"):
        ai_usage.metered_call(settings, "technical", pilot.MODEL, payload, 512,
            lambda: pytest.fail("must not send"), lambda _: None, pilot_once=True,
            pilot_constraints={"policy": policy, "price_version": "other", "rates": {}})
    with pytest.raises(Problem, match="ai_policy"):
        ai_usage.metered_call(settings, "technical", pilot.MODEL, payload, 512,
            lambda: pytest.fail("generic transport must not send"), lambda _: None)
    assert ledger(settings) == []
