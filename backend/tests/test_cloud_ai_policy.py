import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from app.ai_usage import load_policy
from app.config import Settings
from app.errors import Problem
from app.passwords import hash_password


def cloud_settings(**overrides):
    now = datetime.now(timezone.utc)
    policy = {
        "version": "cloud-1", "pilot_id": "full-reading-cloud", "enabled": True,
        "expires_at": (now + timedelta(hours=1)).isoformat(), "budget_usd": "5",
        "max_requests": 100, "permissions": [{"operation": "full_reading", "model": "gpt-6-luna",
        "max_input_tokens": 16000, "max_output_tokens": 50000, "max_cost_usd": "1",
        "payload_hashes": ["a" * 64]}],
    }
    fields = dict(access_mode="cloud", app_origin="https://reader.example",
                  cloud_password_hash=hash_password("test owner password"),
                  openai_api_key="test-key", openai_model="gpt-6-luna", ai_external_enabled=True,
                  ai_policy_json=json.dumps(policy), full_reading_approval_json="{}",
                  cloud_ai_starts_at=now - timedelta(minutes=1),
                  cloud_ai_expires_at=now + timedelta(days=6))
    return Settings(**(fields | overrides)), policy


def test_cloud_policy_requires_explicit_window_and_approval():
    for fields in ({"cloud_ai_starts_at": None}, {"full_reading_approval_json": ""},
                   {"openai_api_key": ""}, {"chat_provider": "openai"}):
        with pytest.raises(ValueError):
            cloud_settings(**fields)
    settings, _ = cloud_settings()
    assert load_policy(settings)[0].budget_usd == 5


@pytest.mark.parametrize("change", ["budget", "pilot", "operation", "model", "expiry", "future"])
def test_cloud_policy_rejects_unbounded_or_other_calls(change):
    settings, policy = cloud_settings()
    if change == "budget":
        policy["budget_usd"] = "5.01"
    elif change == "pilot":
        policy["pilot_id"] = "full-reading-another"
    elif change == "operation":
        policy["permissions"][0]["operation"] = "technical"
    elif change == "model":
        policy["permissions"][0]["model"] = "other"
    elif change == "expiry":
        policy["expires_at"] = (settings.cloud_ai_expires_at + timedelta(seconds=1)).isoformat()
    else:
        settings = settings.model_copy(update={"cloud_ai_starts_at": datetime.now(timezone.utc) + timedelta(hours=1)})
    settings = settings.model_copy(update={"ai_policy_json": SecretStr(json.dumps(policy))})
    with pytest.raises(Problem, match="ai_policy"):
        load_policy(settings)
