import subprocess
import sys
from threading import Event, Timer

from app.container_runtime import BOOTSTRAP_CONFIRMATION, prepare_storage, supervise


def test_normal_start_never_initializes_storage():
    calls = []
    def call(command):
        calls.append(command)
        return 0
    assert prepare_storage(["migrate"], ["storage"], "", call)
    assert calls == [["migrate"], ["storage", "check"]]


def test_confirmed_bootstrap_is_explicit_and_fail_closed():
    calls = []
    def call(command):
        calls.append(command)
        return 0
    assert prepare_storage(["migrate"], ["storage"], BOOTSTRAP_CONFIRMATION, call)
    assert calls == [["migrate"], ["storage", "initialize-new", "--confirm-new-installation"],
                     ["storage", "check"]]
    calls.clear()
    assert not prepare_storage(["migrate"], ["storage"], "true", call)
    assert not calls


def test_bootstrap_failure_never_starts_services():
    calls = []
    def call(command):
        calls.append(command)
        return int(command[0] == "storage")
    assert not prepare_storage(["migrate"], ["storage"], BOOTSTRAP_CONFIRMATION, call)
    assert len(calls) == 2


def test_required_service_exit_stops_container():
    assert supervise([[sys.executable, "-c", "raise SystemExit(0)"],
                      [sys.executable, "-c", "import time; time.sleep(30)"]], Event(), grace=2) == 1


def test_requested_stop_shuts_down_children():
    stopping = Event()
    timer = Timer(0.5, stopping.set)
    timer.start()
    try:
        assert supervise([[sys.executable, "-c", "import time; time.sleep(30)"]], stopping, grace=2) == 0
    finally:
        timer.cancel()


def test_failed_spawn_cleans_up():
    import pytest
    with pytest.raises(OSError):
        supervise([[sys.executable, "-c", "import time; time.sleep(30)"],
                   ["reader-nonexistent-executable-15-4"]], Event(), grace=2)
