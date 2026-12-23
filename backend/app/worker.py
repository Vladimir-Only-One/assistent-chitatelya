import logging
from time import sleep
from uuid import UUID, uuid4

import psycopg

from .config import Settings
from .db import Database, schema_ready
from .jobs import claim_job, fail_job, heartbeat, publish, save_step

LOGGER = logging.getLogger("reader.worker")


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
    db = Database(settings)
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
                            run_demo(db, worker_id, claim)
                        except psycopg.Error:
                            raise
                        except Exception:
                            LOGGER.error("job_failed job_id=%s", claim["id"])
                            fail_job(db, claim, "job_error")
                sleep(settings.worker_poll_seconds)
            except psycopg.Error:
                LOGGER.warning("database_unavailable")
                sleep(settings.worker_poll_seconds)
    except KeyboardInterrupt:
        LOGGER.info("worker_stopped")


if __name__ == "__main__":
    main()
