import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app import ai_usage, essay_pilot as pilot
from app.errors import Problem


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def valid_draft(mode):
    paragraphs = [{"text": text, "sources": [uid]} for uid, text in zip(pilot.CHUNK_IDS, pilot.TEXTS)]
    notes = []
    for kind, provenance in (("meaning", "book"), ("interpretation", "interpretation"),
                             ("question", "reflection")):
        notes.append({"paragraph": 0, "kind": kind, "text": "Возможная опора для чтения.",
                      "chunk_id": pilot.CHUNK_IDS[0], "quote": "Нера нашла на ступенях мокрую тетрадь.",
                      "translation": None, "context_id": None, "context_version": None,
                      "provenance": provenance})
    if mode == "moderate":
        notes.append({"paragraph": 0, "kind": "personal", "text": "Возможный акцент на сообщении о риске.",
                      "chunk_id": pilot.CHUNK_IDS[0], "quote": None, "translation": None,
                      "context_id": pilot.CONTEXT["id"], "context_version": 1, "provenance": "portrait"})
    return {"paragraphs": paragraphs, "notes": notes, "limitations": ["Мотивы героев неизвестны."]}


@pytest.fixture
def approved(db, tmp_path, monkeypatch):
    # Test directory creation without modifying the host ACL.
    monkeypatch.setattr(pilot, "ROOT", tmp_path / "repository")
    def private(path):
        path.mkdir()
        (path / "INCOMPLETE").touch()
    monkeypatch.setattr(pilot, "private_directory", private)
    directory = tmp_path / "pilot"
    pilot.draft_files(directory)
    plan = pilot.prepare()
    save(directory / "policy.json", dict(plan["manifest"]["policy"], enabled=True))
    save(directory / "approval.json", {"approved": True, "manifest_sha256": plan["manifest_sha256"],
                                      "approved_at": datetime.now(timezone.utc).isoformat()})
    settings = db.settings.model_copy(update={"openai_api_key": SecretStr("fake-not-sent")})
    return settings, directory


def sdk(monkeypatch, *, failure=None, after=None):
    calls = []

    class Fake:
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
            assert fields["reasoning"] == {"effort": "none"}
            assert "tools" not in fields
            if failure == "timeout":
                raise TimeoutError()
            if after:
                after()
            context = json.loads(fields["input"][0]["content"])["context"]
            answer = valid_draft("moderate" if context else "neutral")
            if failure == "invalid":
                answer["notes"][0]["quote"] = "Такой цитаты нет."
            if failure == "missing_personal_chunk" and context:
                # Simulate a provider returning a response that violates the schema.
                answer["notes"][-1]["chunk_id"] = None
            return SimpleNamespace(model=pilot.MODEL, status="completed", service_tier="default",
                output_text=json.dumps(answer, ensure_ascii=False),
                usage=SimpleNamespace(input_tokens=2000, output_tokens=1200, total_tokens=3200))

    monkeypatch.setattr("openai.OpenAI", Fake)
    return calls


def ledger(settings):
    with ai_usage.Database(settings).connect() as conn:
        return conn.execute("SELECT * FROM ai_usage ORDER BY created_at, id").fetchall()


def test_offline_plan_and_exact_hashes():
    plan = pilot.prepare()
    assert plan == pilot.prepare()
    manifest = plan["manifest"]
    a, b = manifest["requests"]
    assert manifest["policy"]["enabled"] is False
    assert manifest["policy"]["max_requests"] == 2
    assert pilot.material([])["source_words"] >= 275
    x = json.loads(a["payload"]["turns"][0]["content"])
    y = json.loads(b["payload"]["turns"][0]["content"])
    assert x.pop("context") == []
    assert y.pop("context") == [pilot.CONTEXT]
    assert x == y
    assert a["payload"]["format"] == b["payload"]["format"] == pilot.provider_schema()
    assert pilot.provider_schema()["schema"]["additionalProperties"] is False
    chunk_schema = pilot.provider_schema()["schema"]["$defs"]["Note"]["properties"]["chunk_id"]
    assert chunk_schema == {"type": "string", "enum": list(pilot.CHUNK_IDS)}
    assert "У personal также обязателен ненулевой chunk_id" in pilot.INSTRUCTIONS
    for request in (a, b):
        assert request["sha256"] == ai_usage.payload_digest("reading_pilot", pilot.MODEL,
                                                             request["payload"], pilot.MAX_OUTPUT)
        assert request["input_bound"] <= 16000
    assert sum(float(r["reserve_usd"]) for r in (a, b)) < 1


@pytest.mark.parametrize("change", ["confirm", "approval", "hash", "policy", "plan", "key"])
def test_requires_exact_approval(approved, monkeypatch, change):
    settings, directory = approved
    calls = sdk(monkeypatch)
    confirmed = True
    if change == "confirm":
        confirmed = False
    elif change == "approval":
        save(directory / "approval.json", {"approved": False})
    elif change == "hash":
        save(directory / "approval.json", {"approved": True, "manifest_sha256": "0" * 64,
                                         "approved_at": datetime.now(timezone.utc).isoformat()})
    elif change == "policy":
        save(directory / "policy.json", pilot.prepare()["manifest"]["policy"])
    elif change == "plan":
        save(directory / "plan.json", {})
    elif change == "key":
        settings = settings.model_copy(update={"openai_api_key": SecretStr("")})
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=confirmed)
    assert calls == [] and ledger(settings) == []


def test_success_once_and_isolation(approved, monkeypatch):
    settings, directory = approved
    calls = sdk(monkeypatch)
    result = pilot.execute(settings, directory, confirmed=True)
    assert result["status"] == "succeeded" and len(calls) == 2
    assert not settings.ai_external_enabled
    rows = ledger(settings)
    assert len(rows) == 2 and all(r["status"] == "succeeded" for r in rows)
    assert all(r["operation"] == "reading_pilot" and r["output_tokens"] == 1200 for r in rows)
    assert (directory / "neutral.json").exists() and (directory / "moderate.json").exists()
    assert json.loads((directory / "policy.json").read_text(encoding="utf-8"))["enabled"] is False
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=True)
    save(directory / "policy.json", dict(pilot.prepare()["manifest"]["policy"], enabled=True))
    with pytest.raises(Problem, match="ai_retry"):
        pilot.execute(settings, directory, confirmed=True)
    configured = settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": directory / "policy.json"})
    save(directory / "policy.json", dict(pilot.prepare()["manifest"]["policy"], enabled=True))
    request = pilot.prepare()["manifest"]["requests"][0]
    for operation in ("reading", "reading_pilot"):
        with pytest.raises(Problem, match="ai_policy"):
            ai_usage.authorize(configured, operation, pilot.MODEL, request["payload"], pilot.MAX_OUTPUT)
    assert len(calls) == 2


def test_changed_payload_cannot_use_approved_scope(approved):
    settings, directory = approved
    configured = settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": directory / "policy.json"})
    request = pilot.prepare()["manifest"]["requests"][0]
    changed = dict(request["payload"], instructions="Изменённая инструкция.")
    with ai_usage.reading_pilot_scope(request["sha256"], lambda: None):
        with pytest.raises(Problem, match="ai_policy"):
            ai_usage.authorize(configured, "reading_pilot", pilot.MODEL, changed, pilot.MAX_OUTPUT)


def test_concurrent_runner_is_blocked(approved, monkeypatch):
    settings, directory = approved
    calls = sdk(monkeypatch)
    with ai_usage.Database(settings).connect() as guard:
        guard.execute("SELECT pg_advisory_xact_lock(11011202, hashtext(current_schema()))")
        with pytest.raises(Problem, match="ai_retry"):
            pilot.execute(settings, directory, confirmed=True)
    assert calls == [] and ledger(settings) == []


def test_approval_revoked_after_reservation(approved, monkeypatch):
    settings, directory = approved
    calls = sdk(monkeypatch)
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
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=True)
    assert calls == []
    row, = ledger(settings)
    assert row["status"] == "cancelled" and row["accounted_usd"] == 0


@pytest.mark.parametrize("failure,status", [("timeout", "unknown"), ("invalid", "succeeded")])
def test_failure_stops_without_retry(approved, monkeypatch, failure, status):
    settings, directory = approved
    calls = sdk(monkeypatch, failure=failure)
    with pytest.raises(Problem):
        pilot.execute(settings, directory, confirmed=True)
    row, = ledger(settings)
    assert len(calls) == 1 and row["status"] == status
    if status == "unknown":
        assert row["accounted_usd"] == row["reserved_usd"]
    assert json.loads((directory / "result.json").read_text(encoding="utf-8"))["status"] == "stopped"
    assert json.loads((directory / "policy.json").read_text(encoding="utf-8"))["enabled"] is False
    save(directory / "policy.json", dict(pilot.prepare()["manifest"]["policy"], enabled=True))
    with pytest.raises(Problem, match="ai_retry"):
        pilot.execute(settings, directory, confirmed=True)
    assert len(calls) == 1


def test_disable_between_requests(approved, monkeypatch):
    settings, directory = approved
    def disable():
        save(directory / "policy.json", pilot.prepare()["manifest"]["policy"])
    calls = sdk(monkeypatch, after=disable)
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=True)
    assert len(calls) == 1 and len(ledger(settings)) == 1


def test_missing_personal_chunk_stops_after_two_billed_responses(approved, monkeypatch):
    settings, directory = approved
    calls = sdk(monkeypatch, failure="missing_personal_chunk")
    with pytest.raises(Problem, match="reading_invalid"):
        pilot.execute(settings, directory, confirmed=True)
    rows = ledger(settings)
    assert len(calls) == len(rows) == 2
    assert all(row["status"] == "succeeded" for row in rows)
    assert (directory / "neutral.json").exists() and (directory / "moderate.json").exists()
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "stopped" and result["error_code"] == "reading_invalid"
    assert json.loads((directory / "policy.json").read_text(encoding="utf-8"))["enabled"] is False
    with pytest.raises(Problem, match="ai_policy"):
        pilot.execute(settings, directory, confirmed=True)
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["uuid", "quote", "context", "version", "length", "kind", "sum", "personal", "note_source"])
def test_draft_validation(change):
    draft = valid_draft("moderate")
    if change == "uuid":
        draft["paragraphs"][0]["sources"] = ["00000000-0000-4000-8000-000000000000"]
    elif change == "quote":
        draft["notes"][0]["quote"] = "Выдуманная цитата."
    elif change == "context":
        draft["notes"][-1]["context_id"] = "00000000-0000-4000-8000-000000000000"
    elif change == "version":
        draft["notes"][-1]["context_version"] = 2
    elif change == "length":
        draft["paragraphs"] = draft["paragraphs"][:1]
    elif change == "kind":
        draft["notes"][0]["kind"] = "unknown"
    elif change == "sum":
        draft["notes"] = [dict(draft["notes"][0], quote=pilot.TEXTS[0][:200]) for _ in range(7)] + draft["notes"][1:]
    elif change == "note_source":
        draft["notes"][-1]["chunk_id"] = pilot.CHUNK_IDS[1]
    else:
        draft = valid_draft("moderate")
    with pytest.raises(Problem):
        pilot.validate_draft(json.dumps(draft), "neutral" if change == "personal" else "moderate")
