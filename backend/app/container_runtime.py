"""Single-container entry point. Provisioning is always an explicit operation."""

import argparse
import os
import signal
import subprocess
import sys
import time
from threading import Event

BOOTSTRAP_CONFIRMATION = "YES_I_CONFIRM_NEW_EMPTY_INSTALLATION"


def prepare_storage(migrate, storage, bootstrap, call=subprocess.call):
    # A configured bootstrap is deliberately one-shot. If storage already
    # exists, initialize-new refuses and startup fails until the flag is removed.
    if bootstrap not in ("", BOOTSTRAP_CONFIRMATION):
        return False
    if call(migrate) != 0:
        return False
    if bootstrap and call([*storage, "initialize-new", "--confirm-new-installation"]) != 0:
        return False
    return call([*storage, "check"]) == 0


def stop_child(process):
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except ProcessLookupError:
        pass


def kill_child(process):
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass


def supervise(commands, stopping, grace=15):
    children = []
    try:
        for command in commands:
            children.append(subprocess.Popen(command, start_new_session=os.name == "posix"))
        while not stopping.wait(0.2):
            if any(child.poll() is not None for child in children):
                print("A required service exited; stopping the container.", file=sys.stderr, flush=True)
                return 1
        return 0
    finally:
        for child in children:
            stop_child(child)
        deadline = time.monotonic() + grace
        for child in children:
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                kill_child(child)
                child.wait()


def main():
    parser = argparse.ArgumentParser(description="Cloud container operations")
    parser.add_argument("action", choices=("serve", "migrate", "check", "initialize-new"))
    parser.add_argument("--confirm-new-installation", action="store_true")
    args = parser.parse_args()
    if args.action == "initialize-new" and not args.confirm_new_installation:
        parser.error("Explicit confirmation is required for initialization.")
    if args.action != "initialize-new" and args.confirm_new_installation:
        parser.error("Confirmation is valid only for initialization.")

    # Never fall back to the local database or local authentication defaults.
    if any(not os.environ.get(key) for key in ("DATABASE_URL", "APP_ORIGIN", "CLOUD_PASSWORD_HASH")):
        parser.error("DATABASE_URL, APP_ORIGIN and CLOUD_PASSWORD_HASH are required.")
    if os.environ.get("ACCESS_MODE") != "cloud":
        parser.error("ACCESS_MODE must be cloud.")
    from .config import Settings

    try:
        settings = Settings()
    except ValueError:
        parser.error("Cloud configuration is invalid. Check settings without printing secrets.")

    python = sys.executable
    migrate = [python, "-m", "app.migrate"]
    storage = [python, "-m", "app.cloud_storage"]
    if args.action == "migrate":
        return subprocess.call(migrate)
    if args.action == "check":
        return subprocess.call([*storage, "check"])
    if args.action == "initialize-new":
        return subprocess.call([*storage, "initialize-new", "--confirm-new-installation"])
    bootstrap = os.environ.get("CLOUD_BOOTSTRAP_NEW", "")
    if settings.public_demo_enabled:
        if bootstrap:
            parser.error("Remove the one-time cloud bootstrap flag before enabling the demo.")
        if subprocess.call([python, "-m", "app.demo_storage"]) != 0:
            return 1
    if bootstrap not in ("", BOOTSTRAP_CONFIRMATION):
        parser.error("Invalid CLOUD_BOOTSTRAP_NEW confirmation.")
    if not prepare_storage(migrate, storage, bootstrap):
        return 1

    stopping = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())
    return supervise([
        [python, "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1",
         "--port", "8000", "--no-proxy-headers", "--no-access-log"],
        [python, "-m", "app.worker"],
        ["nginx", "-e", "stderr", "-c", "/app/deploy/nginx.conf", "-g", "daemon off;"],
    ], stopping)


if __name__ == "__main__":
    raise SystemExit(main())
