import io
import wave
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.main import create_app
from app.voice_provider import FixtureAudio
from conftest import ORIGIN
from test_interviews import start

BASE = "/api/voice"


def wav(seconds=0.2, rate=16000, channels=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(b"\0\0" * int(rate * seconds) * channels)
    return out.getvalue()


def enable(client):
    current = client.get(BASE + "/settings").json()
    r = client.put(BASE + "/settings", json={"version": current["version"], "enabled": True})
    assert r.status_code == 200, r.text
    return r.json()


def transcribe(client, session, audio=None, **params):
    return client.post(BASE + "/transcribe", params={"session_id": session["id"], "consent": True, **params},
                       content=wav() if audio is None else audio, headers={"Content-Type": "audio/wav"})


def retain(client, session, **params):
    return client.post(BASE + "/clips", params={"session_id": session["id"], "consent": True, **params},
                       content=wav(), headers={"Content-Type": "audio/wav"})


def test_consent_format_and_text_remains_editable(client, db):
    _, session = start(client, "free")
    assert not client.get(BASE + "/settings").json()["enabled"]
    assert transcribe(client, session).status_code == 503
    enable(client)
    assert transcribe(client, session, consent=False).status_code == 422
    for data in (b"bad", wav(channels=2), wav(seconds=0.01), wav(seconds=31), wav(rate=96000)):
        assert transcribe(client, session, data).status_code == 422
    r = transcribe(client, session)
    assert r.status_code == 200 and r.json()["text"]
    assert client.get(BASE + "/clips").json() == []
    assert client.get("/api/interviews/" + session["id"]).json()["messages"] == []
    sent = client.post("/api/interviews/" + session["id"] + "/messages",
                       json={"request_key": str(uuid4()), "content": "Отредактированный текст"})
    assert sent.status_code == 200 and sent.json()["messages"][0]["content"] == "Отредактированный текст"
    assert client.get(BASE + "/settings").json()["used_requests"] == 1


def test_retention_private_and_deletion(client, db, stub):
    _, ordinary = start(client, "free")
    _, private = start(client, "private")
    enable(client)
    assert retain(client, private, private_session=True, days=1).status_code == 422
    assert transcribe(client, private, private_session=True, retain_days=1, retention_consent=True).status_code == 422
    assert transcribe(client, ordinary, retain_days=1).status_code == 422
    assert transcribe(client, ordinary, retain_days=2, retention_consent=True).status_code == 422
    assert transcribe(client, private, private_session=True).status_code == 200
    assert client.get(BASE + "/clips").json() == []
    assert retain(client, ordinary, consent=False).status_code == 422
    retained = retain(client, ordinary, days=1).json()["id"]
    assert retained and client.get(BASE + "/clips").json()[0]["id"] == retained
    assert client.get(BASE + "/clips/" + retained + "/audio").content == wav()
    assert client.delete(BASE + "/clips/" + retained).status_code == 422
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users(username) VALUES ('voice-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.get(BASE + "/clips").json() == []
        assert other.get(BASE + "/clips/" + retained + "/audio").status_code == 404
        assert other.delete(BASE + "/clips/" + retained, params={"confirmed": True}).status_code == 404
        assert transcribe(other, ordinary).status_code == 404
        assert transcribe(other, private, private_session=True).status_code == 410
    assert client.delete(BASE + "/clips/" + retained, params={"confirmed": True}).status_code == 204
    expiring = retain(client, ordinary, days=7).json()["id"]
    with db.connect() as conn:
        conn.execute("UPDATE voice_clips SET expires_at=now()-interval '1 second' WHERE id=%s", (expiring,))
    assert client.get(BASE + "/clips/" + expiring + "/audio").status_code == 404
    assert client.get(BASE + "/clips").json() == []
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM voice_clips").fetchone()["n"] == 0


def test_speech_limits_provider_failures_and_owner(client, db):
    _, session = start(client, "free")
    enable(client)
    body = {"session_id": session["id"], "consent": False}
    assert client.post(BASE + "/speech", json=body).status_code == 422
    r = client.post(BASE + "/speech", json={**body, "consent": True})
    assert r.status_code == 200 and r.json() == {"engine": "browser_local", "text": session["opening"]}
    assert client.post(BASE + "/speech", json={**body, "consent": True, "message_id": str(uuid4())}).status_code == 404
    db.settings.voice_requests_per_day = 1
    assert transcribe(client, session).status_code == 429
    db.settings.voice_requests_per_day = 10
    class Costly(FixtureAudio):
        def estimate(self, *args):
            return Decimal("1")
    client.app.state.voice_provider = Costly()
    assert transcribe(client, session).status_code == 429
    class Unknown(FixtureAudio):
        def estimate(self, *args):
            return None
    client.app.state.voice_provider = Unknown()
    assert transcribe(client, session).status_code == 422
    class Broken(FixtureAudio):
        def transcribe(self, audio):
            raise RuntimeError("private error")
    client.app.state.voice_provider = Broken()
    assert transcribe(client, session).status_code == 502
    client.app.state.voice_provider = None
    assert transcribe(client, session).status_code == 503
    assert client.get("/api/interviews/" + session["id"]).status_code == 200


def test_size_and_settings_persistence(client, db, stub):
    _, session = start(client, "free")
    saved = enable(client)
    assert client.put(BASE + "/settings", json={"enabled": False, "version": 0}).status_code == 409
    db.settings.voice_max_bytes = 1024
    assert transcribe(client, session, b"x" * 1025).status_code == 413
    with TestClient(create_app(db.settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN}) as restarted:
        assert restarted.get(BASE + "/settings").json()["version"] == saved["version"]
        assert restarted.get(BASE + "/settings").json()["enabled"]


def test_upgrade_14_to_15(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations(version integer PRIMARY KEY)")
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version > 14:
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        conn.execute("INSERT INTO users(username) VALUES ('preserved-voice')")
    migrate(db)
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
        assert conn.execute("SELECT 1 FROM users WHERE username='preserved-voice'").fetchone()
        assert conn.execute("SELECT count(*) AS n FROM voice_clips").fetchone()["n"] == 0
