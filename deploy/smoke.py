"""Disposable Docker-only cloud smoke test. Never uses the project's database."""
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import time
import uuid


def docker(*args, env=None, check=True):
    return subprocess.run(["docker", *args], env=env, text=True, capture_output=True,
                          check=check, timeout=180).stdout.strip()


def request(port, path, method="GET", body=None, cookie=None, csrf=None):
    headers = {"Host": "reader.example", "Origin": "https://reader.example"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    if csrf:
        headers["X-CSRF-Token"] = csrf
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        return response.status, {key.lower(): value for key, value in response.getheaders()}, response.read()
    finally:
        conn.close()


def wait_ready(port):
    for _ in range(60):
        try:
            if request(port, "/api/health")[0] == 200:
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise RuntimeError("Application readiness timeout")


def verify_application(port, password, restart):
    """Exercise only synthetic data and verify it survives an application restart."""
    wait_ready(port)
    assert request(port, "/")[0] == 200
    assert request(port, "/api/books")[0] == 401
    status, headers, body = request(port, "/api/auth/login", "POST", {"password": password})
    assert status == 200
    cookie = headers["set-cookie"].split(";", 1)[0]
    csrf = json.loads(body)["csrf"]
    assert request(port, "/api/books", cookie=cookie)[0] == 200
    assert request(port, "/api/dialogs", "POST", {"title": "Synthetic smoke"}, cookie)[0] == 403
    status, _, body = request(port, "/api/dialogs", "POST", {"title": "Synthetic smoke"}, cookie, csrf)
    assert status == 201
    dialog_id = json.loads(body)["id"]
    status, _, body = request(port, "/api/jobs", "POST", {
        "request_key": str(uuid.uuid4()), "type": "demo", "text": "Synthetic worker test",
    }, cookie, csrf)
    assert status == 202
    job_id = json.loads(body)["id"]
    for _ in range(60):
        status, _, body = request(port, f"/api/jobs/{job_id}", cookie=cookie)
        assert status == 200
        job = json.loads(body)
        if job["status"] == "succeeded":
            break
        if job["status"] in ("failed", "cancelled"):
            raise RuntimeError("Synthetic worker job failed")
        time.sleep(1)
    else:
        raise RuntimeError("Synthetic worker job timed out")
    restart()
    wait_ready(port)
    assert request(port, "/api/auth/session", cookie=cookie)[0] == 200
    status, _, body = request(port, "/api/dialogs", cookie=cookie)
    assert status == 200 and any(item["id"] == dialog_id for item in json.loads(body))
    status, _, body = request(port, f"/api/jobs/{job_id}", cookie=cookie)
    assert status == 200 and json.loads(body)["status"] == "succeeded"
    assert request(port, "/api/auth/logout", "POST", {}, cookie)[0] == 403
    assert request(port, "/api/auth/logout", "POST", {}, cookie, csrf)[0] == 200
    assert request(port, "/api/books", cookie=cookie)[0] == 401


def main():
    # Fail before allocating resources if the Docker CLI or engine is unavailable.
    try:
        docker("info")
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Docker is unavailable. No smoke resources were created.") from None
    suffix = uuid.uuid4().hex
    net, volume, db, web = (f"reader154-{kind}-{suffix}" for kind in ("net", "data", "db", "web"))
    image = os.environ.get("READER_SMOKE_IMAGE", "reader-15-4:local")
    password = secrets.token_hex(24)
    db_password = secrets.token_hex(24)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=131072, r=8, p=1,
                            maxmem=256 * 1024 * 1024, dklen=32)
    env = dict(os.environ, POSTGRES_PASSWORD=db_password, POSTGRES_USER="reader", POSTGRES_DB="reader",
               DATABASE_URL=f"postgresql://reader:{db_password}@{db}:5432/reader",
               APP_ORIGIN="https://reader.example", CLOUD_PASSWORD_HASH=f"scrypt-v1${salt.hex()}${digest.hex()}")
    flags = ["--network", net, "-v", f"{volume}:/data", "-e", "DATABASE_URL", "-e", "APP_ORIGIN",
             "-e", "CLOUD_PASSWORD_HASH"]
    created_net = created_volume = created_db = created_web = False
    try:
        docker("network", "create", "--internal", net)
        created_net = True
        docker("volume", "create", volume)
        created_volume = True
        docker("run", "-d", "--name", db, "--network", net, "--tmpfs", "/var/lib/postgresql/data",
               "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_USER", "-e", "POSTGRES_DB",
               "postgres:17.12-bookworm", env=env)
        created_db = True
        for _ in range(60):
            try:
                docker("exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "reader", "-d", "reader")
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL readiness timeout")
        docker("run", "--rm", *flags, image, "migrate", env=env)
        docker("run", "--rm", *flags, image, "initialize-new", "--confirm-new-installation", env=env)
        docker("run", "-d", "--name", web, "-p", "127.0.0.1::8080", *flags, image, env=env)
        created_web = True
        port = int(docker("port", web, "8080/tcp").rsplit(":", 1)[1])
        verify_application(port, password, lambda: docker("restart", web))
        docker("run", "--rm", *flags, image, "check", env=env)
        print("Cloud smoke passed. HTTPS termination still requires a platform check.")
    finally:
        # Names are random and only resources created by this invocation are removed.
        for name, created in ((web, created_web), (db, created_db)):
            if created:
                docker("rm", "-f", name, check=False)
        if created_volume:
            docker("volume", "rm", volume, check=False)
        if created_net:
            docker("network", "rm", net, check=False)


if __name__ == "__main__":
    main()
