from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.cloud_access import demo_token, valid_demo_token
from app.config import Settings
from app.passwords import hash_password


def demo_fields(root):
    now = datetime.now(timezone.utc)
    return dict(access_mode="cloud", app_origin="https://reader.example",
                cloud_password_hash=hash_password("test owner password"),
                cloud_storage_root=root, public_demo_enabled=True,
                public_demo_starts_at=now - timedelta(minutes=1),
                public_demo_expires_at=now + timedelta(days=6))


def test_demo_window_and_token(tmp_path):
    fields = demo_fields(tmp_path)
    settings = Settings(**fields)
    assert settings.cloud_storage_root == tmp_path / "public-demo"
    token = demo_token(settings)
    assert valid_demo_token(settings, token)
    assert not valid_demo_token(settings, token + "x")
    assert not valid_demo_token(settings, None)
    with pytest.raises(ValueError):
        Settings(**(fields | {"public_demo_expires_at": datetime.now(timezone.utc) + timedelta(days=8)}))
    expired = Settings(**(fields | {"public_demo_starts_at": datetime.now(timezone.utc) - timedelta(days=2),
                                   "public_demo_expires_at": datetime.now(timezone.utc) - timedelta(days=1)}))
    assert not valid_demo_token(expired, token)


def test_demo_isolated_from_owner(db, tmp_path, monkeypatch):
    from app import db as database, demo_storage
    from app.main import create_app
    schema = "demo_test_" + uuid4().hex
    monkeypatch.setattr(database, "DEMO_SCHEMA", schema)
    monkeypatch.setattr(demo_storage, "DEMO_SCHEMA", schema)
    settings = Settings(**(db.settings.model_dump() | demo_fields(tmp_path)))
    demo_storage.prepare(settings)
    with db.connect() as conn:
        private_id = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
    with TestClient(create_app(settings), base_url="https://reader.example",
                    headers={"Origin": "https://reader.example"}) as client:
        assert client.get("/api/profile").status_code == 401
        session = client.get("/api/auth/session").json()
        assert session["mode"] == "demo" and session["authenticated"]
        profile = client.get("/api/profile").json()
        assert profile["id"] != str(private_id)
        assert client.get("/api/books").json() == []
        assert client.post("/api/dialogs", json={"title": "Test"}).status_code == 403
        assert client.post("/api/dialogs", json={"title": "Test"},
                           headers={"X-CSRF-Token": session["csrf"]}).status_code == 201
    # This schema is uniquely created by this test in the isolated test database.
    from psycopg import sql
    with db.connect() as conn:
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
