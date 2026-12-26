import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from app import ai_usage as ai
from app.errors import Problem

MODEL = "test-text"
PAYLOAD = {"turns": [{"role": "user", "content": "Вымышленный маяк"}]}


@pytest.fixture
def policy_env(db, tmp_path, monkeypatch):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({"version": "test-v1", "currency": "USD", "unit_tokens": 1000000,
        "models": {MODEL: {"kind": "responses", "max_input_tokens": 16000, "input": "1",
                           "cached_input": "0.1", "input_upper": "2", "output": "4"},
                   "test-embed": {"kind": "embedding", "max_input_tokens": 16000, "input": "1",
                                  "cached_input": "1", "input_upper": "1", "output": "0"}}}), encoding="utf-8")
    monkeypatch.setattr(ai, "PRICES", prices)
    path = tmp_path / "policy.json"
    settings = db.settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": path,
        "openai_api_key": __import__("pydantic").SecretStr("secret-test-never-log")})
    policy = {"version": "policy-v1", "pilot_id": "pilot", "enabled": True,
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "budget_usd": "1", "max_requests": 10, "permissions": [{
            "operation": "technical", "model": MODEL, "max_input_tokens": 16000,
            "max_output_tokens": 100, "max_cost_usd": "0.1",
            "payload_hashes": [ai.payload_digest("technical", MODEL, PAYLOAD, 100)]}]}
    def save():
        path.write_text(json.dumps(policy), encoding="utf-8")
    save()
    return settings, policy, save


def call(settings, send=lambda: ("test-text", 20, 5, 3)):
    return ai.metered_call(settings, "technical", MODEL, PAYLOAD, 100, send, lambda result: result)


def rows(settings):
    with ai.Database(settings).connect() as conn:
        return conn.execute("SELECT * FROM ai_usage ORDER BY created_at, id").fetchall()


@pytest.mark.parametrize("change", ["disabled", "key", "expired", "missing", "model", "price",
                                    "input", "output", "payload", "operation", "invalid"])
def test_fail_closed(policy_env, change):
    settings, policy, save = policy_env
    perm = policy["permissions"][0]
    if change == "disabled":
        settings = settings.model_copy(update={"ai_external_enabled": False})
    elif change == "key":
        settings = settings.model_copy(update={"openai_api_key": __import__("pydantic").SecretStr("")})
    elif change == "expired":
        policy["expires_at"] = "2000-01-01T00:00:00Z"
    elif change == "missing":
        policy["enabled"] = False
    elif change == "model":
        perm["model"] = "other"
    elif change == "price":
        # A valid permission for a model absent from the catalog is also rejected.
        with pytest.raises(Problem, match="ai_policy"):
            ai.authorize(settings, "technical", "unpriced", PAYLOAD, 100)
        return
    elif change == "input":
        perm["max_input_tokens"] = 20
    elif change == "output":
        perm["max_output_tokens"] = 99
    elif change == "payload":
        perm["payload_hashes"] = ["0" * 64]
    elif change == "operation":
        perm["operation"] = "interview"
    elif change == "invalid":
        policy["unexpected"] = True
    save()
    with pytest.raises(Problem, match="ai_policy"):
        call(settings, lambda: pytest.fail("must not send"))
    assert rows(settings) == []


def test_accounting_no_payload_or_secret_and_no_duplicate(policy_env, caplog):
    settings, _, _ = policy_env
    assert call(settings)[1:] == (20, 5, 3)
    row, = rows(settings)
    assert row["status"] == "succeeded"
    assert row["accounted_usd"] == ai.cost(20, 5, 3, ai.load_price(MODEL, "responses")[2])
    assert row["accounted_usd"] < row["reserved_usd"]
    with pytest.raises(Problem, match="ai_retry"):
        call(settings, lambda: pytest.fail("duplicate sent"))
    assert "secret-test-never-log" not in str(rows(settings)) + caplog.text
    assert "Вымышленный маяк" not in str(rows(settings)) + caplog.text
    ai.approve_retry(ai.Database(settings), row["id"])
    call(settings)
    with pytest.raises(Problem, match="ai_retry"):
        call(settings)


def test_unknown_holds_reserve_and_manual_retry_rechecks(policy_env):
    settings, policy, save = policy_env
    def timeout():
        raise TimeoutError()
    with pytest.raises(TimeoutError):
        call(settings, timeout)
    row, = rows(settings)
    assert row["status"] == "unknown" and row["accounted_usd"] == row["reserved_usd"]
    with pytest.raises(Problem, match="ai_retry"):
        call(settings, lambda: pytest.fail("automatic retry"))
    ai.approve_retry(ai.Database(settings), row["id"])
    policy["enabled"] = False
    save()
    with pytest.raises(Problem, match="ai_policy"):
        call(settings, lambda: pytest.fail("kill switch"))
    policy["enabled"] = True
    save()
    call(settings)
    with pytest.raises(Problem, match="ai_retry"):
        call(settings)
    assert len(rows(settings)) == 2
    ai.reconcile(ai.Database(settings), row["id"], 10, 0, 0)
    assert rows(settings)[0]["status"] == "succeeded"


def test_budget_count_and_recovery(policy_env):
    settings, policy, save = policy_env
    policy["budget_usd"] = "0.000001"
    save()
    with pytest.raises(Problem, match="ai_budget"):
        call(settings)
    policy["budget_usd"] = "1"
    policy["permissions"][0]["max_cost_usd"] = "0.000001"
    save()
    with pytest.raises(Problem, match="ai_budget"):
        call(settings)
    policy["permissions"][0]["max_cost_usd"] = "0.1"
    save()
    with ai.recovery_scope(True), pytest.raises(Problem, match="ai_retry"):
        call(settings)
    policy["max_requests"] = 1
    save()
    call(settings)
    with pytest.raises(Problem, match="ai_budget"):
        call(settings)


def test_concurrent_reservations_cannot_overspend(policy_env):
    settings, policy, save = policy_env
    second = {"turns": [{"role": "user", "content": "Другой вымышленный маяк"}]}
    policy["permissions"][0]["payload_hashes"].append(ai.payload_digest("technical", MODEL, second, 100))
    reserve = ai.authorize(settings, "technical", MODEL, PAYLOAD, 100)[-1]
    policy["budget_usd"] = str(reserve + Decimal("0.000000001"))
    save()
    barrier, lock, sent = Barrier(2), Lock(), []
    def run(payload):
        barrier.wait()
        def send():
            with lock:
                sent.append(True)
            # Keep the first reservation outstanding until both have attempted it.
            import time
            time.sleep(0.3)
            return (MODEL, 20, 5, 0)
        try:
            ai.metered_call(settings, "technical", MODEL, payload, 100, send, lambda r: r)
            return "ok"
        except Problem as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, [PAYLOAD, second]))
    assert sorted(results) == ["ai_budget", "ok"]
    assert len(sent) == 1


def test_embedding_and_unverifiable_usage(policy_env):
    settings, policy, save = policy_env
    payload = {"text": "Вымышленный текст", "dimensions": 64}
    policy["permissions"].append({"operation": "embedding", "model": "test-embed", "max_input_tokens": 16000,
        "max_output_tokens": 0, "max_cost_usd": "0.1",
        "payload_hashes": [ai.payload_digest("embedding", "test-embed", payload, 0)]})
    save()
    with pytest.raises(Problem, match="ai_usage_unknown"):
        ai.metered_call(settings, "embedding", "test-embed", payload, 0,
                        lambda: None, lambda _: ("wrong-model", 10, 0, 0))
    row, = rows(settings)
    assert row["status"] == "unknown" and row["accounted_usd"] == row["reserved_usd"]
    with pytest.raises(Problem, match="ai_policy"):
        ai.authorize(settings, "reading", MODEL, PAYLOAD, 100)


def test_switch_changed_after_reservation_cancels_without_send(policy_env, monkeypatch):
    settings, policy, save = policy_env
    original = ai.load_policy
    calls = 0
    def switch(settings):
        nonlocal calls
        calls += 1
        if calls == 2:
            policy["enabled"] = False
            save()
        return original(settings)
    monkeypatch.setattr(ai, "load_policy", switch)
    with pytest.raises(Problem, match="ai_policy"):
        call(settings, lambda: pytest.fail("disabled policy sent"))
    row, = rows(settings)
    assert row["status"] == "cancelled" and row["accounted_usd"] == 0


def test_observed_overrun_blocks_pilot_until_reconciled(policy_env):
    settings, _, _ = policy_env
    with pytest.raises(Problem, match="ai_usage_unknown"):
        call(settings, lambda: (MODEL, 20000, 5, 0))
    row, = rows(settings)
    assert row["status"] == "unknown" and row["accounted_usd"] > row["reserved_usd"]
    ai.approve_retry(ai.Database(settings), row["id"])
    with pytest.raises(Problem, match="ai_budget"):
        call(settings)
    ai.reconcile(ai.Database(settings), row["id"], 20, 5, 0)
    call(settings)


def test_real_adapters_are_gated_and_use_fake_sdk(policy_env, monkeypatch):
    from app.interview_model import OpenAIInterview, ROLES
    from app.llm import OpenAIResponses
    from app.work_adapters import ANALYSIS_PROMPT, OpenAIAnalyzer, OpenAIEmbeddings
    from app.work_contracts import ChunkAnalysis
    settings, policy, save = policy_env
    settings = settings.model_copy(update={"openai_model": MODEL, "openai_max_output_tokens": 100,
        "work_embedding_model": "test-embed", "work_embedding_dimensions": 64, "work_analysis_model": MODEL})
    instructions, contract = ROLES["companion"]
    data = {"messages": [{"role": "user", "content": "Вымышленная реплика"}]}
    payload = {"turns": [{"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
               "instructions": instructions, "format": {"type": "json_schema", "name": "interview_companion_v1",
               "strict": True, "schema": contract.model_json_schema()}}
    embed = {"text": "Вымышленный маяк", "dimensions": 64}
    chunk = {"id": "test-chunk", "content": "Лев зажёг фонарь."}
    work_payload = {"turns": [{"role": "user", "content": json.dumps(
        {"chunk": chunk, "previous": [], "genre": "fiction"}, ensure_ascii=False)}],
        "instructions": ANALYSIS_PROMPT, "format": {"type": "json_schema", "name": "ChunkAnalysis",
        "strict": True, "schema": ChunkAnalysis.model_json_schema()}}
    for operation, model, material, maximum in (
            ("interview", MODEL, payload, 100), ("embedding", "test-embed", embed, 0),
            ("work_analysis", MODEL, work_payload, 100)):
        policy["permissions"].append({"operation": operation, "model": model, "max_input_tokens": 16000,
            "max_output_tokens": maximum, "max_cost_usd": "0.1",
            "payload_hashes": [ai.payload_digest(operation, model, material, maximum)]})
    save()
    sent = []
    class SDK:
        def __init__(self, **options):
            assert options["max_retries"] == 0
            self.responses = SimpleNamespace(create=self.respond)
            self.embeddings = SimpleNamespace(create=self.embed)
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def respond(self, **fields):
            sent.append(fields)
            assert fields["store"] is False
            return SimpleNamespace(model=MODEL, status="completed",
                output_text='{"summary":"Фонарь","claims":[],"limitation":null}',
                usage=SimpleNamespace(input_tokens=20, output_tokens=5, total_tokens=25))
        def embed(self, **fields):
            sent.append(fields)
            return SimpleNamespace(model="test-embed", data=[SimpleNamespace(embedding=[0.1] * 64)],
                                   usage=SimpleNamespace(prompt_tokens=5))
    monkeypatch.setattr("openai.OpenAI", SDK)
    interview = OpenAIInterview(OpenAIResponses(settings))
    assert interview.run("companion", data).total_tokens == 25
    assert len(OpenAIEmbeddings(settings).embed(embed["text"])) == 64
    assert OpenAIAnalyzer(settings).analyze(chunk, [], "fiction").summary == "Фонарь"
    assert len(sent) == 3
    assert {row["operation"] for row in rows(settings)} == {"interview", "embedding", "work_analysis"}
    with pytest.raises(Problem, match="ai_policy"):
        interview.run("companion", {"messages": [{"role": "user", "content": "Другой текст"}]})
    assert len(sent) == 3
