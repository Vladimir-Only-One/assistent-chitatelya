import io
import wave
from decimal import Decimal

from . import interviews
from .db import lock_owner
from .errors import Problem


def settings(conn, owner, config, provider):
    row = conn.execute("SELECT enabled,version FROM voice_settings WHERE owner_id=%s", (owner,)).fetchone()
    used = conn.execute("""SELECT requests,cost FROM voice_usage WHERE owner_id=%s
        AND day=(now() AT TIME ZONE 'UTC')::date""", (owner,)).fetchone()
    return {"enabled": row["enabled"] if row else False, "version": row["version"] if row else 0,
            "provider": provider.name if provider else "disabled", "max_bytes": config.voice_max_bytes,
            "max_seconds": config.voice_max_seconds, "request_limit": config.voice_requests_per_day,
            "budget": config.voice_daily_budget, "used_requests": used["requests"] if used else 0,
            "used_cost": used["cost"] if used else 0}


def update_settings(db, owner, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = conn.execute("SELECT version FROM voice_settings WHERE owner_id=%s", (owner,)).fetchone()
        if (row["version"] if row else 0) != fields.version:
            raise Problem("voice_version")
        conn.execute("""INSERT INTO voice_settings(owner_id,enabled) VALUES (%s,%s) ON CONFLICT(owner_id)
            DO UPDATE SET enabled=excluded.enabled,version=voice_settings.version+1""", (owner, fields.enabled))


def normalize_audio(data, config):
    if len(data) > config.voice_max_bytes:
        raise Problem("voice_size")
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            channels, width, rate, frames, compression, _ = wav.getparams()
            if channels != 1 or width != 2 or not 8000 <= rate <= 48000 or compression != "NONE":
                raise ValueError()
            if frames < rate // 10 or frames > rate * config.voice_max_seconds:
                raise ValueError()
            pcm = wav.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError()
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(pcm)
        return out.getvalue(), round(frames * 1000 / rate)
    except (wave.Error, EOFError, ValueError, OverflowError):
        raise Problem("voice_format") from None


def reserve(conn, db, owner, provider, operation, duration=0, characters=0):
    lock_owner(conn, owner)
    current = settings(conn, owner, db.settings, provider)
    if not current["enabled"] or not provider or provider.name != db.settings.voice_provider:
        raise Problem("voice_disabled")
    try:
        cost = provider.estimate(operation, duration, characters)
    except Exception:
        raise Problem("voice_cost") from None
    if not isinstance(cost, Decimal) or not cost.is_finite() or cost < 0 or cost.as_tuple().exponent < -6:
        raise Problem("voice_cost")
    if current["used_requests"] >= db.settings.voice_requests_per_day or current["used_cost"] + cost > db.settings.voice_daily_budget:
        raise Problem("voice_limit")
    conn.execute("""INSERT INTO voice_usage(owner_id,day,requests,cost) VALUES (%s,(now() AT TIME ZONE 'UTC')::date,1,%s)
        ON CONFLICT(owner_id,day) DO UPDATE SET requests=voice_usage.requests+1,cost=voice_usage.cost+excluded.cost""",
        (owner, cost))


def session_context(db, private_sessions, owner, session_id, private, message_id=None):
    if private:
        view = private_sessions.read(owner, session_id)
        session = view["session"]
        if session["mode"] != "private":
            raise Problem("not_found")
        if message_id:
            message = next((m for m in view["messages"] if m["id"] == message_id and m["role"] == "assistant"), None)
            if not message:
                raise Problem("not_found")
            return session["status"], message["content"]
        return session["status"], session["opening"]
    with db.connect() as conn:
        session = interviews.session_row(conn, owner, session_id)
        if session["mode"] == "private":
            raise Problem("not_found")
        if message_id:
            message = conn.execute("""SELECT content FROM messages WHERE owner_id=%s AND dialog_id=%s
                AND id=%s AND role='assistant'""", (owner, session_id, message_id)).fetchone()
            if not message:
                raise Problem("not_found")
            return session["status"], message["content"]
        return session["status"], session["opening"]


def transcribe(db, provider, private_sessions, owner, session_id, private, data, consent, retention_consent, days):
    if not consent:
        raise Problem("voice_consent")
    # Retention is a separate operation after transcription.
    if days is not None or retention_consent:
        raise Problem("voice_retention")
    status, _ = session_context(db, private_sessions, owner, session_id, private)
    if status != "active":
        raise Problem("voice_session")
    audio, duration = normalize_audio(data, db.settings)
    with db.connect() as conn:
        reserve(conn, db, owner, provider, "transcribe", duration=duration)
    try:
        transcript = provider.transcribe(audio)
        if not isinstance(transcript, str) or not transcript.strip() or len(transcript) > db.settings.chat_max_chars:
            raise ValueError()
    except Exception:
        raise Problem("voice_failed") from None
    return {"text": transcript}


def retain(db, private_sessions, owner, session_id, private, data, consent, days):
    if not consent or private or days not in (1, 7):
        raise Problem("voice_retention")
    session_context(db, private_sessions, owner, session_id, False)
    audio, duration = normalize_audio(data, db.settings)
    with db.connect() as conn:
        lock_owner(conn, owner)
        if not settings(conn, owner, db.settings, None)["enabled"]:
            raise Problem("voice_disabled")
        return conn.execute("""INSERT INTO voice_clips(owner_id,session_id,audio,duration_ms,expires_at)
            VALUES (%s,%s,%s,%s,clock_timestamp()+(%s * interval '1 day')) RETURNING id""",
            (owner, session_id, audio, duration, days)).fetchone()


def speech(db, provider, private_sessions, owner, fields):
    if not fields.consent:
        raise Problem("voice_consent")
    _, text = session_context(db, private_sessions, owner, fields.session_id, fields.private_session, fields.message_id)
    if len(text) > 4000:
        raise Problem("voice_size")
    with db.connect() as conn:
        reserve(conn, db, owner, provider, "speech", characters=len(text))
    try:
        return provider.speech(text)
    except Exception:
        raise Problem("voice_failed") from None


def purge(db):
    with db.connect() as conn:
        conn.execute("DELETE FROM voice_clips WHERE expires_at<=clock_timestamp()")


def clips(db, owner):
    purge(db)
    with db.connect() as conn:
        return conn.execute("""SELECT id,session_id,duration_ms,created_at,expires_at FROM voice_clips
            WHERE owner_id=%s AND expires_at>clock_timestamp() ORDER BY created_at DESC""", (owner,)).fetchall()


def clip_audio(db, owner, item):
    with db.connect() as conn:
        row = conn.execute("""SELECT audio FROM voice_clips WHERE owner_id=%s AND id=%s
            AND expires_at>clock_timestamp()""", (owner, item)).fetchone()
        if not row:
            raise Problem("not_found")
        return bytes(row["audio"])


def delete_clip(db, owner, item):
    with db.connect() as conn:
        if not conn.execute("DELETE FROM voice_clips WHERE owner_id=%s AND id=%s", (owner, item)).rowcount:
            raise Problem("not_found")
