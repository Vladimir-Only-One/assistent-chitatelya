"""Single-owner cloud sessions. The local profile remains the data owner."""
import hashlib
import hmac
import re
import secrets
import time

import psycopg
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from .errors import Problem
from .passwords import verify_password

router = APIRouter(prefix="/api/auth")
COOKIE = "__Host-reader_session"
DEMO_COOKIE = "__Host-reader_demo"
SESSION_SECONDS = 12 * 60 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def digest(value):
    return hashlib.sha256(value.encode("ascii")).digest()


def csrf_for(token):
    return digest("reader-csrf-v1:" + token).hex()


def fingerprint(settings):
    return hashlib.sha256(settings.cloud_password_hash.get_secret_value().encode("ascii")).digest()


def demo_signature(settings, value):
    return hmac.new(fingerprint(settings), ("reader-demo-v1:" + value).encode("ascii"), hashlib.sha256).hexdigest()


def demo_token(settings):
    expires = min(int(time.time()) + SESSION_SECONDS, int(settings.public_demo_expires_at.timestamp()))
    value = f"{expires}.{secrets.token_urlsafe(32)}"
    return f"{value}.{demo_signature(settings, value)}"


def valid_demo_token(settings, token):
    if not settings.public_demo_active() or not token or not re.fullmatch(r"[0-9]{10}[.][A-Za-z0-9_-]{43}[.][0-9a-f]{64}", token):
        return False
    value, signature = token.rsplit(".", 1)
    expires = int(value.split(".", 1)[0])
    return time.time() < expires <= settings.public_demo_expires_at.timestamp() and hmac.compare_digest(
        signature, demo_signature(settings, value))


def session_owner(db, token):
    if not token or not TOKEN.fullmatch(token):
        return None
    with db.connect() as conn:
        row = conn.execute("""SELECT s.owner_id, s.credential_fingerprint FROM cloud_sessions s
            JOIN users u ON u.id=s.owner_id WHERE s.token_hash=%s AND s.expires_at > now()
            AND u.username='local-test'""", (digest(token),)).fetchone()
    if row and hmac.compare_digest(bytes(row["credential_fingerprint"]), fingerprint(db.settings)):
        return row["owner_id"]
    return None


def login(db, password):
    # Serialize attempts across processes. Failed attempts must commit.
    with db.connect() as conn:
        conn.execute("""INSERT INTO cloud_login_limits(singleton,failures,window_start)
            VALUES (true,0,now()) ON CONFLICT DO NOTHING""")
        limit = conn.execute("""SELECT failures, window_start <= now() - interval '15 minutes' AS expired
            FROM cloud_login_limits WHERE singleton FOR UPDATE""").fetchone()
        if limit["expired"]:
            conn.execute("UPDATE cloud_login_limits SET failures=0,window_start=now() WHERE singleton")
        elif limit["failures"] >= 5:
            return "limited", None
        if len(password.encode("utf-8")) > 1024 or not verify_password(
                password, db.settings.cloud_password_hash.get_secret_value()):
            conn.execute("UPDATE cloud_login_limits SET failures=failures+1 WHERE singleton")
            return "invalid", None
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()
        if not owner:
            raise Problem("profile_unavailable")
        token = secrets.token_urlsafe(32)
        conn.execute("UPDATE cloud_login_limits SET failures=0,window_start=now() WHERE singleton")
        conn.execute("DELETE FROM cloud_sessions WHERE expires_at <= now()")
        conn.execute("""INSERT INTO cloud_sessions(token_hash,owner_id,credential_fingerprint,expires_at)
            VALUES (%s,%s,%s,now() + interval '12 hours')""",
            (digest(token), owner["id"], fingerprint(db.settings)))
    return "ok", token


async def authorize(scope, db):
    """Check access before reading a potentially large request body."""
    from starlette.requests import Request
    request = Request(scope)
    path, method = scope["path"], scope["method"]
    if db.settings.public_demo_enabled:
        if not db.settings.public_demo_active():
            return "auth_required"
        token = request.cookies.get(DEMO_COOKIE)
        valid = valid_demo_token(db.settings, token)
        scope["state"]["cloud_token"] = token if valid else None
        if method == "GET" and path in ("/api/health", "/api/auth/session"):
            return None
        if path in ("/api/auth/login", "/api/auth/logout") or not valid:
            return "auth_required"
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            supplied = Headers(scope=scope).getlist("x-csrf-token")
            if len(supplied) != 1 or not hmac.compare_digest(supplied[0].encode("utf-8"), csrf_for(token).encode("ascii")):
                return "csrf"
        return None
    public = (method == "GET" and path in ("/api/health", "/api/auth/session")) or (
        method == "POST" and path == "/api/auth/login")
    token = request.cookies.get(COOKIE)
    try:
        owner = await run_in_threadpool(session_owner, db, token)
    except psycopg.Error:
        return "database_unavailable"
    scope["state"]["cloud_owner"] = owner
    scope["state"]["cloud_token"] = token if owner else None
    if not public and not owner:
        return "auth_required"
    if not public and method in ("POST", "PUT", "PATCH", "DELETE"):
        supplied = Headers(scope=scope).getlist("x-csrf-token")
        if not token or len(supplied) != 1 or not hmac.compare_digest(
                supplied[0].encode("utf-8"), csrf_for(token).encode("ascii")):
            return "csrf"
    return None


class LoginBody(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=1024)


@router.get("/session")
def session(request: Request, response: Response):
    if request.app.state.db.settings.access_mode == "local":
        return {"mode": "local", "authenticated": True, "csrf": None}
    settings = request.app.state.db.settings
    token = getattr(request.state, "cloud_token", None)
    if settings.public_demo_enabled:
        if not settings.public_demo_active():
            raise Problem("auth_required")
        if not token:
            token = demo_token(settings)
            response.set_cookie(DEMO_COOKIE, token, max_age=min(SESSION_SECONDS, max(1, int(
                settings.public_demo_expires_at.timestamp() - time.time()))), secure=True, httponly=True,
                samesite="strict", path="/")
        return {"mode": "demo", "authenticated": True, "csrf": csrf_for(token)}
    return {"mode": "cloud", "authenticated": bool(token), "csrf": csrf_for(token) if token else None}


@router.post("/login")
def sign_in(body: LoginBody, request: Request, response: Response):
    db = request.app.state.db
    if db.settings.access_mode != "cloud":
        raise Problem("not_found")
    result, token = login(db, body.password.get_secret_value())
    if result == "limited":
        raise Problem("login_limited")
    if result != "ok":
        raise Problem("login_invalid")
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=True, httponly=True,
                        samesite="strict", path="/")
    return {"mode": "cloud", "authenticated": True, "csrf": csrf_for(token)}


@router.post("/logout")
def sign_out(request: Request, response: Response):
    db = request.app.state.db
    if db.settings.access_mode != "cloud":
        raise Problem("not_found")
    token = request.state.cloud_token
    with db.connect() as conn:
        conn.execute("DELETE FROM cloud_sessions WHERE token_hash=%s", (digest(token),))
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return {"mode": "cloud", "authenticated": False, "csrf": None}
