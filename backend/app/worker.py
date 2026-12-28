import logging
from threading import Event, Thread
from time import sleep
from uuid import UUID, uuid4

import psycopg

from .config import Settings
from .ai_usage import recovery_scope
from . import books, work_analysis, reading
from .errors import Problem
from .db import Database, schema_ready
from .jobs import claim_job, fail_job, heartbeat, publish, renew_lease, save_step

LOGGER = logging.getLogger("reader.worker")


def run_book(db, worker_id, claim):
    stopped = Event()

    def keep_alive():
        while not stopped.wait(max(0.5, db.settings.job_lease_seconds / 3)):
            try:
                if not renew_lease(db, claim):
                    return
                heartbeat(db, worker_id)
            except psycopg.Error:
                return

    renewal = Thread(target=keep_alive, daemon=True)
    renewal.start()
    try:
        if claim["type"] == "essay":
            reading.process(db, claim)
        elif claim["type"] == "work":
            work_analysis.process(db, claim)
        else:
            books.process(db, claim)
    finally:
        stopped.set()
        renewal.join()


def run_demo(db: Database, worker_id: UUID, claim: dict):
    state = claim["checkpoint"]
    for step in range(claim["progress"] + 1, 4):
        heartbeat(db, worker_id)
        sleep(db.settings.demo_step_seconds)
        if step == 1:
            lines = [" ".join(line.split()) for line in claim["params"]["text"].splitlines()]
            state = {"lines": [line for line in lines if line]}
        elif step == 2:
            if claim["params"]["simulate_failure"] and claim["attempts"] == 1:
                fail_job(db, claim, "demo_failure")
                return
            state = {"lines": state["lines"], "line_count": len(state["lines"])}
        else:
            publish(db, claim, {"lines": state["line_count"], "words": sum(len(line.split()) for line in state["lines"])})
            return
        if not save_step(db, claim, step, state):
            return


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings()
    db = Database(settings, runtime=True)
    if settings.access_mode == "cloud":
        from .cloud_storage import check
        check(settings, db)
    worker_id = uuid4()
    LOGGER.info("worker_started")
    try:
        while True:
            try:
                with db.connect() as conn:
                    available = schema_ready(conn)
                if available:
                    heartbeat(db, worker_id)
                    claim = claim_job(db)
                    if claim is not None:
                        try:
                            with recovery_scope(claim["reclaimed"]):
                                if claim["type"] in ("book", "work", "essay"):
                                    run_book(db, worker_id, claim)
                                else:
                                    run_demo(db, worker_id, claim)
                        except psycopg.Error:
                            raise
                        except Problem as error:
                            if claim["type"] == "essay":
                                reading.fail(db, claim, error.code)
                            elif claim["type"] == "work":
                                work_analysis.fail(db, claim, error.code)
                            elif claim["type"] == "book":
                                books.fail_claim(db, claim)
                            else:
                                fail_job(db, claim, error.code)
                        except Exception:
                            LOGGER.error("job_failed job_id=%s", claim["id"])
                            if claim["type"] == "essay":
                                reading.fail(db, claim, "job_error")
                            elif claim["type"] == "work":
                                work_analysis.fail(db, claim, "job_error")
                            elif claim["type"] == "book":
                                books.fail_claim(db, claim)
                            else:
                                fail_job(db, claim, "job_error")
                sleep(settings.worker_poll_seconds)
            except psycopg.Error:
                LOGGER.warning("database_unavailable")
                sleep(settings.worker_poll_seconds)
    except KeyboardInterrupt:
        LOGGER.info("worker_stopped")


if __name__ == "__main__":
    main()
