from decimal import Decimal
import socket
import time
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.external_provider import FixtureExternalSearch
from app.external_url import UnsafeURL, fetch_url, resolve_public
from app.main import create_app
from conftest import ORIGIN
from test_book_connections import book

BASE = "/api/external"


class Tracking(FixtureExternalSearch):
    def __init__(self):
        self.calls = []
        self.cost = Decimal("0")

    def estimate(self, query):
        return self.cost

    def search(self, query):
        self.calls.append(query)
        return super().search(query)


def preview(client, query="Выбор", **context):
    r = client.post(BASE + "/searches/preview", json={"query": query, **context})
    assert r.status_code == 201, r.text
    return r.json()


def execute(client, p, consent=True):
    return client.post(BASE + "/searches/" + p["id"] + "/execute", json={"consent": consent})


def test_explicit_one_use_consent_and_cancel(client):
    tracker = Tracking()
    client.app.state.external_search_provider = tracker
    p = preview(client)
    assert p["transmitted_fields"] == ["query"] and not tracker.calls
    assert execute(client, p, False).status_code == 422 and not tracker.calls
    assert client.post(BASE + "/searches/" + p["id"] + "/cancel").json()["status"] == "cancelled"
    assert execute(client, p).status_code == 409 and not tracker.calls
    p = preview(client, "Новый запрос")
    response = execute(client, p)
    assert response.status_code == 200 and len(response.json()["materials"]) == 2
    assert tracker.calls == ["Новый запрос"]
    assert execute(client, p).status_code == 409 and len(tracker.calls) == 1
    assert all(m["verification"] == "unverified" for m in response.json()["materials"])


def test_limits_cost_failure_empty_and_expiry(client, db):
    tracker = Tracking()
    client.app.state.external_search_provider = tracker
    db.settings.external_requests_per_day = 1
    p = preview(client)
    tracker.cost = Decimal("1")
    assert execute(client, p).status_code == 422 and not tracker.calls
    p = preview(client)
    assert execute(client, p).status_code == 429 and not tracker.calls
    tracker.cost = Decimal("NaN")
    assert client.post(BASE + "/searches/preview", json={"query": "Выбор"}).status_code == 422
    tracker.cost = Decimal("0")
    p = preview(client)
    with db.connect() as conn:
        conn.execute("UPDATE external_searches SET expires_at=now()-interval '1 second' WHERE id=%s", (p["id"],))
    assert execute(client, p).status_code == 409 and not tracker.calls
    assert execute(client, preview(client, "ошибка")).status_code == 502
    assert tracker.calls == ["ошибка"]
    assert execute(client, preview(client)).status_code == 429
    assert client.get(BASE + "/settings").json()["used_requests"] == 1
    db.settings.external_requests_per_day = 3
    assert execute(client, preview(client, "пусто")).json()["materials"] == []


def test_material_lifecycle_context_and_isolation(client, db, stub):
    bid, _ = book(client, db, "Тестовая книга")
    q = client.post("/api/knowledge/nodes", json={"kind": "question", "name": "Почему выбор?"}).json()["id"]
    p = preview(client, "Выбор", book_id=bid, question_id=q)
    m = execute(client, p).json()["materials"][0]
    assert m["book_id"] == bid and m["question_id"] == q
    path = BASE + "/materials/" + m["id"]
    fields = {"version": 1, "state": "saved", "note": "Полезно для сравнения", "reviewed": False,
              "book_id": bid, "question_id": q}
    assert client.patch(path, json=fields).status_code == 422
    fields["reviewed"] = True
    saved = client.patch(path, json=fields).json()
    assert saved["verification"] == "user_reviewed" and saved["version"] == 2
    assert client.get(BASE + "/materials", params={"query": "ПОЛЕЗНО"}).json()[0]["id"] == m["id"]
    assert client.patch(path, json=fields).status_code == 409
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users(username) VALUES ('external-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.get(BASE + "/materials").json() == []
        assert other.get(path).status_code == 404
        assert other.get(BASE + "/searches/" + p["id"]).status_code == 404
        assert other.post(BASE + "/searches/preview", json={"query": "x", "book_id": bid}).status_code == 404
        assert other.patch(path, json={**fields, "version": 2}).status_code == 404
    edited = client.patch(path, json={**fields, "version": 2, "note": "Уточнение"}).json()
    assert edited["version"] == 3
    assert client.delete(path, params={"version": 3}).status_code == 422
    assert client.delete(path, params={"version": 2, "confirmed": "true"}).status_code == 409
    assert client.delete(path, params={"version": 3, "confirmed": "true"}).status_code == 204
    assert client.get(path).status_code == 404 and client.get(BASE + "/materials").json() == []
    second = execute(client, preview(client)).json()["materials"][0]
    rejected = client.patch(BASE + "/materials/" + second["id"],
                            json={"version": 1, "state": "rejected"}).json()
    assert rejected["state"] == "rejected" and rejected["verification"] == "unverified"
    assert client.get(BASE + "/materials").json() == []


def test_disabled_and_invalid_inputs(client, db):
    db.settings.external_provider = "disabled"
    assert not client.get(BASE + "/settings").json()["enabled"]
    assert client.post(BASE + "/searches/preview", json={"query": "x"}).status_code == 503
    db.settings.external_provider = "fixture"
    for data in ({"query": " "}, {"query": "x" * 501}, {"query": "x", "book_id": str(uuid4())},
                 {"query": "x", "history": "private"}):
        assert client.post(BASE + "/searches/preview", json=data).status_code in (404, 422)


def resolver(*addresses):
    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in addresses]
    return resolve


def test_url_allowlist_dns_redirect_and_bounds():
    hosts = {"example.org", "other.example"}
    public = resolver("8.8.8.8")
    assert resolve_public("https://example.org/a?q=1", hosts, public) == ("example.org", "8.8.8.8", "/a?q=1")
    for url in ("http://example.org", "https://127.0.0.1", "https://example.org:444",
                "https://user@example.org", "https://example.org/#x", "https://evil.org", "file:///etc/passwd"):
        with pytest.raises(UnsafeURL):
            resolve_public(url, hosts, public)
    for addresses in (("127.0.0.1",), ("169.254.169.254",), ("8.8.8.8", "10.0.0.1"), ()):
        with pytest.raises(UnsafeURL):
            resolve_public("https://example.org", hosts, resolver(*addresses))
    calls = []
    def redirect(host, address, path, timeout, max_bytes):
        calls.append((host, address))
        return 302, {"location": "https://other.example/x"}, b""
    with pytest.raises(UnsafeURL):
        fetch_url("https://example.org", hosts, resolver=public, send=redirect, max_redirects=1)
    assert len(calls) == 2
    with pytest.raises(UnsafeURL):
        fetch_url("https://example.org", hosts, resolver=public,
                  send=lambda *args: (302, {"location": "https://127.0.0.1"}, b""))
    for headers, body in (({"content-type": "text/plain"}, b"12345"),
                          ({"content-type": "application/octet-stream"}, b"1")):
        with pytest.raises(UnsafeURL):
            fetch_url("https://example.org", hosts, resolver=public, max_bytes=4,
                      send=lambda *args: (200, headers, body))
    assert fetch_url("https://example.org", hosts, resolver=public,
                     send=lambda *args: (200, {"content-type": "text/plain"}, b"ok"))[1] == b"ok"
    def slow(*args):
        time.sleep(0.02)
        return 200, {"content-type": "text/plain"}, b"late"
    with pytest.raises(TimeoutError):
        fetch_url("https://example.org", hosts, resolver=public, send=slow, timeout=0.01)


def test_upgrade_12_to_13(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations(version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version > 12:
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        conn.execute("INSERT INTO users(username) VALUES ('preserved-external')")
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT 1 FROM users WHERE username='preserved-external'").fetchone()
        assert conn.execute("SELECT count(*) AS n FROM external_materials").fetchone()["n"] == 0
