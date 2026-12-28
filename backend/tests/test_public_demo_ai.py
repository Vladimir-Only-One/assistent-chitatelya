from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.ai_usage import load_policy
from app.config import Settings
from app.errors import Problem
from app.full_reading import live_approval
from app.passwords import hash_password


def demo_settings(**overrides):
    now = datetime.now(timezone.utc)
    fields = dict(access_mode="cloud", app_origin="https://reader.example",
                  cloud_password_hash=hash_password("test owner password"),
                  cloud_storage_root=__import__("pathlib").Path("/data").absolute(),
                  public_demo_enabled=True, public_demo_starts_at=now - timedelta(minutes=1),
                  public_demo_expires_at=now + timedelta(days=6),
                  ai_external_enabled=True, openai_api_key="test-key", openai_model="gpt-6-luna",
                  cloud_ai_starts_at=now - timedelta(minutes=1),
                  cloud_ai_expires_at=now + timedelta(days=5))
    return Settings(**(fields | overrides))


def test_demo_ai_requires_specific_plan_consent_and_global_budget():
    settings = demo_settings()
    row = {"digest": "a" * 64, "snapshot": {"model": "gpt-6-luna", "reserve_usd": "0.5"}}
    with pytest.raises(Problem):
        live_approval(settings, row)
    policy = live_approval(settings, row | {"public_consent_at": True})
    assert policy.budget_usd == Decimal("5")
    assert policy.pilot_id == "full-reading-cloud"
    assert policy.permissions[0].payload_hashes == ["a" * 64]
    with pytest.raises(Problem):
        live_approval(settings, row | {"public_consent_at": True, "snapshot": {
            "model": "gpt-6-luna", "reserve_usd": "5.01"}})
    with pytest.raises(Problem):
        load_policy(settings)


def test_demo_ai_cannot_outlive_public_access():
    with pytest.raises(ValueError):
        demo_settings(cloud_ai_expires_at=datetime.now(timezone.utc) + timedelta(days=8))
