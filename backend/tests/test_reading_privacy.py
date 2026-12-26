from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4
from unittest.mock import Mock

import openai
import pytest

from app import reading_privacy as privacy
from app.ai_usage import authorize
from app.config import Settings
from app.errors import Problem
from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from psycopg import sql


def setup_preview(client, **changes):
    sources = client.post("/api/reading-consent/demo").json()
    book = next(s for s in sources if s["kind"] == "book")
    portrait = next(s for s in sources if s["origin"] == "direct_statement" and s["eligible"])
    body = {"book": {"id": book["id"], "version": book["version"]}, "mode": "moderate",
            "context": [{"id": portrait["id"], "version": portrait["version"]}],
            "fragments": [0, 1], "model": "gpt-6-luna", **changes}
    return sources, portrait, body


def prepare(client, body):
    response = client.post("/api/reading-consent/previews", json=body)
    assert response.status_code == 200
    return response.json()


def confirm(client, p, digest=None):
    return client.post(f"/api/reading-consent/previews/{p['id']}/confirm",
                       json={"digest": digest or p["digest"], "confirmed": True})


def test_preview_is_exact_local_and_neutral_excludes_portrait(client, db):
    sources, portrait, body = setup_preview(client)
    with db.connect() as conn:
        before = conn.execute("SELECT count(*) AS n FROM ai_usage").fetchone()["n"]
    p = prepare(client, body)
    assert p["external_enabled"] is False
    assert p["reserve_usd"] is not None and not p["blockers"]
    assert p["data"]["context"][0]["id"] == portrait["id"]
    user_message = json.loads(p["messages"][1]["content"])
    assert user_message == p["data"]
    excluded = [s for s in sources if not s["eligible"]]
    assert all(s["content"] is None for s in excluded)
    for s in excluded:
        assert s["id"] not in json.dumps(p["messages"])
    neutral = prepare(client, {**body, "mode": "neutral", "context": []})
    assert neutral["data"]["context"] == []
    assert portrait["id"] not in json.dumps(neutral["messages"])
    assert neutral["digest"] != p["digest"]
    assert client.post("/api/reading-consent/previews", json={**body, "mode": "neutral"}).status_code == 422
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM ai_usage").fetchone()["n"] == before


def test_confirmation_revoke_export_and_delete(client):
    _, _, body = setup_preview(client)
    p = prepare(client, body)
    assert confirm(client, p, "0" * 64).status_code == 409
    assert confirm(client, p).json()["state"] == "confirmed"
    assert confirm(client, p).status_code == 409
    base = f"/api/reading-consent/previews/{p['id']}"
    metadata = client.get(base + "/metadata").json()
    assert metadata["state"] == "confirmed" and "messages" not in metadata
    assert client.post(base + "/revoke").status_code == 204
    assert client.get(base + "/metadata").json()["state"] == "revoked"
    assert confirm(client, p).status_code == 409
    assert client.delete(base).status_code == 204
    assert client.get(base + "/metadata").status_code == 404


def test_source_revision_and_deletion_invalidate_snapshots(client):
    _, portrait, body = setup_preview(client)
    p = prepare(client, body)
    assert client.post(f"/api/reading-consent/sources/{portrait['id']}/revise").status_code == 200
    assert confirm(client, p).status_code == 409
    response = client.get(f"/api/reading-consent/previews/{p['id']}")
    assert response.status_code == 409
    assert "источник изменён или удалён" in response.json()["error"]["message"]
    assert client.delete(f"/api/reading-consent/sources/{portrait['id']}").status_code == 200
    assert client.get(f"/api/reading-consent/previews/{p['id']}/metadata").status_code == 404
    assert all(s["id"] != portrait["id"] for s in client.post("/api/reading-consent/demo").json())


@pytest.mark.parametrize("kind", ["private", "rejected", "archived"])
def test_ineligible_context_never_enters_preview(client, kind):
    sources, _, body = setup_preview(client)
    source = next(s for s in sources if s["kind"] == "private") if kind == "private" else next(
        s for s in sources if s["status"] == kind)
    response = client.post("/api/reading-consent/previews", json={**body,
        "context": [{"id": source["id"], "version": source["version"]}]})
    assert response.status_code in (409, 422)


@pytest.mark.parametrize("changes", [{"model": "gpt-unknown"}, {"model": ""},
                                    {"max_input_tokens": 10}, {"context": []}])
def test_missing_price_or_limits_block_confirmation(client, changes):
    _, _, body = setup_preview(client, **changes)
    p = prepare(client, body)
    assert p["blockers"]
    assert confirm(client, p).status_code == 422


def test_expiry_policy_and_owner_isolation(client, db, monkeypatch):
    _, _, body = setup_preview(client)
    p = prepare(client, body)
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
        with pytest.raises(Problem, match="not_found"):
            privacy.get_preview(conn, other, p["id"])
        with pytest.raises(Problem, match="not_found"):
            privacy.export_metadata(conn, other, p["id"])
        with pytest.raises(Problem, match="not_found"):
            privacy.delete_preview(conn, other, p["id"])
    with monkeypatch.context() as patch:
        patch.setattr(privacy, "POLICY_VERSION", "new-policy")
        assert confirm(client, p).status_code == 409
        response = client.get(f"/api/reading-consent/previews/{p['id']}")
        assert "Версия политики изменилась" in response.json()["error"]["message"]
    with db.connect() as conn:
        conn.execute("UPDATE reading_privacy_previews SET expires_at=%s WHERE id=%s",
                     (datetime.now(timezone.utc) - timedelta(seconds=1), p["id"]))
    assert confirm(client, p).status_code == 409
    response = client.get(f"/api/reading-consent/previews/{p['id']}")
    assert "Срок действия снимка истёк" in response.json()["error"]["message"]


def test_changed_parameters_change_hash_and_reading_remains_blocked(client):
    _, _, body = setup_preview(client)
    a = prepare(client, body)
    b = prepare(client, {**body, "pages": "3-4", "max_output_tokens": 1024})
    assert a["digest"] != b["digest"]
    assert confirm(client, b, a["digest"]).status_code == 409
    with pytest.raises(Problem, match="ai_policy"):
        authorize(Settings(openai_api_key="test-placeholder", ai_external_enabled=True),
                  "reading", "gpt-6-luna", {}, 512)
    assert client.post("/api/reading-consent/previews", json={**body, "model": "sk-test-secret"}).status_code == 422


def test_price_change_invalidates_consent(client, monkeypatch):
    _, _, body = setup_preview(client)
    p = prepare(client, body)
    original = privacy.load_price
    def changed_price(*args):
        version, cap, rates = original(*args)
        return version, cap, {**rates, "output": rates["output"] * 2}
    monkeypatch.setattr(privacy, "load_price", changed_price)
    assert confirm(client, p).status_code == 409


def test_preview_never_constructs_openai_client(client, monkeypatch):
    transport = Mock(side_effect=AssertionError("External client must not be used"))
    monkeypatch.setattr(openai, "OpenAI", transport)
    _, _, body = setup_preview(client)
    p = prepare(client, body)
    assert confirm(client, p).status_code == 200
    assert client.post(f"/api/reading-consent/previews/{p['id']}/revoke").status_code == 204
    transport.assert_not_called()


def test_retention_purges_old_metadata(client, db):
    _, _, body = setup_preview(client)
    p = prepare(client, body)
    with db.connect() as conn:
        conn.execute("UPDATE reading_privacy_previews SET created_at=%s WHERE id=%s",
                     (datetime.now(timezone.utc) - timedelta(hours=25), p["id"]))
    privacy.purge(db)
    assert client.get(f"/api/reading-consent/previews/{p['id']}/metadata").status_code == 404


def test_migration_preserves_existing_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version == SCHEMA_VERSION:
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        marker = conn.execute("INSERT INTO users(username) VALUES ('fictional-migration-test') RETURNING id").fetchone()["id"]
        tables = [r["table_name"] for r in conn.execute("""SELECT table_name FROM information_schema.tables
            WHERE table_schema=current_schema() AND table_type='BASE TABLE'""")]
        def counts():
            return {t: conn.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(t))).fetchone()["n"]
                    for t in tables if t != "schema_migrations"}
        before = counts()
    migrate(db)
    with db.connect() as conn:
        assert counts() == before
        assert conn.execute("SELECT id FROM users WHERE id=%s", (marker,)).fetchone()
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
