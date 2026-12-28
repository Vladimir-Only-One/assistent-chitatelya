import pytest
import asyncio
from fastapi.testclient import TestClient

from app.cloud_access import COOKIE
from app.config import Settings
from app.main import create_app
from app.passwords import hash_password, verify_password

ORIGIN = "https://reader.example"
PASSWORD = "synthetic owner password"


@pytest.fixture
def cloud(db, tmp_path):
    from app.cloud_storage import initialize_new
    settings = Settings(**(db.settings.model_dump() | {
        "access_mode": "cloud", "app_origin": ORIGIN, "cloud_password_hash": hash_password(PASSWORD),
        "cloud_storage_root": tmp_path, "book_storage_dir": tmp_path / "books",
        "privacy_journal_dir": tmp_path / "privacy-journal",
        "ai_external_enabled": False, "ai_policy_file": None, "full_reading_approval_file": None,
    }))
    from app.db import Database
    initialize_new(settings, Database(settings))
    with TestClient(create_app(settings), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        yield client


def sign_in(client):
    response = client.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 200
    return response.json()["csrf"], response


def test_cloud_configuration_fails_closed():
    encoded = hash_password(PASSWORD)
    assert verify_password(PASSWORD, encoded) and not verify_password("wrong", encoded)
    for fields in ({"app_origin": "http://reader.example", "cloud_password_hash": encoded},
                   {"app_origin": ORIGIN, "cloud_password_hash": ""},
                   {"app_origin": ORIGIN + "/", "cloud_password_hash": encoded},
                   {"app_origin": ORIGIN, "cloud_password_hash": encoded, "ai_external_enabled": True},
                   {"app_origin": ORIGIN, "cloud_password_hash": encoded, "chat_provider": "openai"}):
        with pytest.raises(ValueError):
            Settings(access_mode="cloud", **fields)
    with pytest.raises(ValueError):
        Settings(access_mode="local", app_origin=ORIGIN)


def test_unauthenticated_upload_rejected_before_body_is_read():
    settings = Settings(access_mode="cloud", app_origin=ORIGIN, cloud_password_hash=hash_password(PASSWORD))
    app = create_app(settings)
    messages = []
    scope = {"type": "http", "asgi": {"version": "3.0"}, "method": "POST", "scheme": "https",
             "path": "/api/books", "raw_path": b"/api/books", "query_string": b"",
             "headers": [(b"host", b"reader.example"), (b"origin", b"https://reader.example")]}
    async def receive():
        raise AssertionError("Unauthenticated body must not be read")
    async def send(message):
        messages.append(message)
    asyncio.run(app(scope, receive, send))
    assert messages[0]["status"] == 401


def test_cloud_requires_session_and_rejects_proxy_spoofing(cloud):
    assert cloud.get("/api/health").status_code == 200
    assert cloud.get("/api/auth/session").json()["authenticated"] is False
    for path in ("/api/profile", "/api/books", "/api/ready", "/api/dialogs", "/api/portrait"):
        assert cloud.get(path, headers={"X-Owner-ID": "anything", "X-Forwarded-User": "owner",
                                       "X-Forwarded-Host": "reader.example"}).status_code == 401
    assert cloud.get("/api/profile", headers={"Host": "evil.example", "X-Forwarded-Host": "reader.example"}).status_code == 403
    assert cloud.post("/api/auth/login", json={"password": PASSWORD},
                      headers={"Origin": "https://evil.example"}).status_code == 403
    assert cloud.post("/api/auth/login", json={"password": PASSWORD},
                      headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_session_csrf_logout_and_owner(cloud, db):
    csrf, response = sign_in(cloud)
    cookie = response.headers["set-cookie"]
    assert COOKIE in cookie and "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    assert "Domain=" not in cookie
    assert cloud.get("/api/auth/session").json()["csrf"] == csrf
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
    assert cloud.get("/api/profile").json()["id"] == str(owner)
    assert cloud.post("/api/dialogs", json={"title": "Test"}).status_code == 403
    assert cloud.post("/api/dialogs", json={"title": "Test"}, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert cloud.post("/api/dialogs", json={"title": "Test"}, headers={"X-CSRF-Token": csrf,
                      "Origin": "https://evil.example"}).status_code == 403
    assert cloud.post("/api/dialogs", json={"title": "Test"}, headers={"X-CSRF-Token": csrf}).status_code == 201
    old_cookie = cloud.cookies.get(COOKIE)
    assert cloud.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert cloud.get("/api/profile", headers={"Cookie": f"{COOKIE}={old_cookie}"}).status_code == 401


def test_expiration_and_password_rotation(cloud, db):
    sign_in(cloud)
    with db.connect() as conn:
        conn.execute("UPDATE cloud_sessions SET credential_fingerprint=%s", (b"changed",))
    assert cloud.get("/api/profile").status_code == 401
    sign_in(cloud)
    with db.connect() as conn:
        conn.execute("UPDATE cloud_sessions SET expires_at=now() - interval '1 second'")
    assert cloud.get("/api/profile").status_code == 401


def test_persistent_login_limit_and_window_reset(cloud, db):
    for _ in range(5):
        assert cloud.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
    assert cloud.post("/api/auth/login", json={"password": PASSWORD},
                      headers={"X-Forwarded-For": "192.0.2.1"}).status_code == 429
    with db.connect() as conn:
        conn.execute("UPDATE cloud_login_limits SET window_start=now() - interval '16 minutes'")
    sign_in(cloud)
    with db.connect() as conn:
        assert conn.execute("SELECT failures FROM cloud_login_limits").fetchone()["failures"] == 0


def test_local_mode_unchanged(client):
    assert client.get("/api/auth/session").json() == {"mode": "local", "authenticated": True, "csrf": None}
    assert client.get("/api/profile").status_code == 200
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 404
    assert client.post("/api/dialogs", json={"title": "Test"}, headers={"Origin": "https://evil.example"}).status_code == 403
