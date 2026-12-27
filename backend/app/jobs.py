from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .contracts import NewJob
from .db import Database, consume_request, lock_owner
from .errors import Problem

JOB_FIELDS = """j.id, j.type, j.status, j.attempts, j.max_attempts, j.progress,
                j.error_code, j.created_at, j.updated_at, r.result"""


def query_jobs(conn, owner: UUID, job_id: UUID | None = None):
    base = f"""SELECT {JOB_FIELDS} FROM jobs j LEFT JOIN job_results r
                  ON (r.owner_id, r.job_id) = (j.owner_id, j.id) WHERE j.owner_id = %s AND j.type='demo'"""
    if job_id is None:
        return conn.execute(f"{base} ORDER BY j.created_at DESC, j.id", (owner,)).fetchall()
    row = conn.execute(f"{base} AND j.id = %s", (owner, job_id)).fetchone()
    if row is None:
        raise Problem("not_found")
    return row


def list_jobs(db: Database, owner: UUID):
    with db.connect() as conn:
        return query_jobs(conn, owner)


def get_job(db: Database, owner: UUID, job_id: UUID):
    with db.connect() as conn:
        return query_jobs(conn, owner, job_id)


def job_capacity(conn, db: Database, owner: UUID) -> None:
    row = conn.execute(
        "SELECT count(*) AS pending FROM jobs WHERE owner_id = %s AND status IN ('queued', 'running')", (owner,),
    ).fetchone()
    if row["pending"] >= db.settings.jobs_max_pending:
        raise Problem("local_limit")


def create_job(db: Database, owner: UUID, fields: NewJob):
    params = {"text": fields.text, "simulate_failure": fields.simulate_failure}
    with db.connect() as conn:
        lock_owner(conn, owner)
        replay = conn.execute(
            "SELECT id, type, params FROM jobs WHERE owner_id = %s AND request_key = %s", (owner, fields.request_key),
        ).fetchone()
        if replay:
            if replay["params"] != params or replay["type"] != fields.type:
                raise Problem("request_key_conflict")
            return query_jobs(conn, owner, replay["id"])

        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        job_capacity(conn, db, owner)
        row = conn.execute(
            """INSERT INTO jobs (owner_id, request_key, type, params, max_attempts)
               VALUES (%s,%s,%s,%s,%s) RETURNING id""",
            (owner, fields.request_key, fields.type, Jsonb(params), db.settings.jobs_max_attempts),
        ).fetchone()
        return query_jobs(conn, owner, row["id"])


def retry_job(db: Database, owner: UUID, job_id: UUID):
    with db.connect() as conn:
        lock_owner(conn, owner)
        job = query_jobs(conn, owner, job_id)
        if job["status"] != "failed" or job["attempts"] >= job["max_attempts"]:
            raise Problem("conflict")
        job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        changed = conn.execute(
            """UPDATE jobs SET status = 'queued', error_code = NULL, updated_at = clock_timestamp()
               WHERE owner_id = %s AND id = %s AND status = 'failed' RETURNING id""", (owner, job_id),
        ).fetchone()
        if changed is None:
            raise Problem("conflict")
        return query_jobs(conn, owner, job_id)


def cancel_job(db: Database, owner: UUID, job_id: UUID):
    with db.connect() as conn:
        changed = conn.execute(
            """UPDATE jobs SET status = 'cancelled', lease_id = NULL, lease_expires_at = NULL,
                   updated_at = clock_timestamp()
               WHERE owner_id = %s AND id = %s AND status IN ('queued','running') RETURNING id""", (owner, job_id),
        ).fetchone()
        job = query_jobs(conn, owner, job_id)
        if changed is None and job["status"] != "cancelled":
            raise Problem("conflict")
        return job


def worker_available(conn, threshold_seconds: int) -> bool:
    row = conn.execute(
        """SELECT EXISTS (SELECT 1 FROM worker_heartbeats
                          WHERE seen_at > clock_timestamp() - (%s * interval '1 second')) AS available""",
        (threshold_seconds,),
    ).fetchone()
    return row["available"]


def heartbeat(db: Database, worker_id: UUID) -> None:
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO worker_heartbeats VALUES (%s, clock_timestamp())
               ON CONFLICT (worker_id) DO UPDATE SET seen_at = clock_timestamp()""", (worker_id,),
        )
        conn.execute("DELETE FROM worker_heartbeats WHERE seen_at < clock_timestamp() - interval '1 day'")


def claim_job(db: Database):
    with db.connect() as conn:
        conn.execute(
            """UPDATE jobs SET status = 'failed', error_code = 'job_interrupted',
                   lease_id = NULL, lease_expires_at = NULL, updated_at = clock_timestamp()
               WHERE id IN (SELECT id FROM jobs WHERE status = 'running' AND attempts >= max_attempts
                   AND lease_expires_at <= clock_timestamp() FOR UPDATE SKIP LOCKED)""",
        )
        conn.execute("""UPDATE books b SET status='failed',error_code='job_interrupted',
                        version=b.version+1,updated_at=clock_timestamp()
                        FROM book_jobs bj JOIN jobs j ON (j.owner_id,j.id)=(bj.owner_id,bj.job_id)
                        WHERE (b.owner_id,b.id)=(bj.owner_id,bj.book_id)
                        AND b.status IN ('queued','processing') AND j.type='book' AND j.status='failed' AND j.error_code='job_interrupted'
                        AND NOT EXISTS (SELECT 1 FROM book_jobs newer JOIN jobs nj ON (nj.owner_id,nj.id)=(newer.owner_id,newer.job_id)
                            WHERE (newer.owner_id,newer.book_id)=(bj.owner_id,bj.book_id) AND nj.type='book'
                            AND nj.created_at > j.created_at)""")
        conn.execute("""UPDATE work_runs r SET status='failed',error_code='job_interrupted',
                        updated_at=clock_timestamp() FROM jobs j
                        WHERE j.owner_id=r.owner_id AND j.type='work' AND j.params->>'run_id'=r.id::text
                        AND j.status='failed' AND j.error_code='job_interrupted' AND r.status IN ('queued','running')
                        AND NOT EXISTS (SELECT 1 FROM jobs newer WHERE newer.owner_id=j.owner_id
                            AND newer.type='work' AND newer.params->>'run_id'=r.id::text
                            AND newer.created_at>j.created_at)""")
        conn.execute("""UPDATE reading_essays e SET status='failed',error_code='job_interrupted',
                        updated_at=clock_timestamp() FROM jobs j WHERE (e.owner_id,e.job_id)=(j.owner_id,j.id)
                        AND j.type='essay' AND j.status='failed' AND j.error_code='job_interrupted'
                        AND e.status IN ('queued','running')""")
        conn.execute("""UPDATE full_reading_steps s SET state=CASE WHEN p.execution='live' THEN 'unknown' ELSE 'pending' END,
                        updated_at=clock_timestamp() FROM full_reading_plans p JOIN jobs j
                        ON (j.owner_id,j.id)=(p.owner_id,p.job_id)
                        WHERE (s.owner_id,s.plan_id)=(p.owner_id,p.id) AND s.state='sending'
                        AND j.status='failed' AND j.error_code='job_interrupted'
                        AND p.state IN ('confirmed','running')""")
        conn.execute("""UPDATE full_reading_plans p SET state=CASE WHEN EXISTS (
                          SELECT 1 FROM full_reading_steps s WHERE (s.owner_id,s.plan_id)=(p.owner_id,p.id)
                          AND s.state='unknown') THEN 'unknown' ELSE 'paused' END
                        FROM jobs j WHERE (j.owner_id,j.id)=(p.owner_id,p.job_id)
                        AND j.status='failed' AND j.error_code='job_interrupted'
                        AND p.state IN ('confirmed','running')""")
        conn.execute("""UPDATE work_runs r SET status='failed',error_code='job_interrupted',
                        updated_at=clock_timestamp() FROM full_reading_plans p
                        WHERE (r.owner_id,r.id)=(p.owner_id,p.run_id)
                        AND p.state IN ('paused','unknown') AND r.status='running'""")
        return conn.execute(
            """WITH candidate AS (
                   SELECT id, owner_id, status FROM jobs WHERE attempts < max_attempts AND (
                       status = 'queued' OR (status = 'running' AND lease_expires_at <= clock_timestamp())
                   ) ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
               )
               UPDATE jobs j SET status = 'running', attempts = j.attempts + 1, lease_id = %s,
                   lease_expires_at = clock_timestamp() + (%s * interval '1 second'), updated_at = clock_timestamp()
               FROM candidate c WHERE (j.owner_id, j.id) = (c.owner_id, c.id)
               RETURNING j.id, j.owner_id, j.type, j.params, j.lease_id, j.attempts, j.progress, j.checkpoint,
                         (c.status = 'running') AS reclaimed""",
            (uuid4(), db.settings.job_lease_seconds),
        ).fetchone()


CURRENT_LEASE = """owner_id = %s AND id = %s AND lease_id = %s AND status = 'running'
                   AND lease_expires_at > clock_timestamp()"""


def lease_params(claim: dict) -> tuple:
    return claim["owner_id"], claim["id"], claim["lease_id"]


def renew_lease(db: Database, claim: dict) -> bool:
    with db.connect() as conn:
        return conn.execute(
            f"""UPDATE jobs SET lease_expires_at=clock_timestamp()+(%s * interval '1 second')
                WHERE {CURRENT_LEASE} RETURNING id""",
            (db.settings.job_lease_seconds, *lease_params(claim)),
        ).fetchone() is not None


def save_step(db: Database, claim: dict, step: int, state: dict) -> bool:
    with db.connect() as conn:
        row = conn.execute(
            f"""UPDATE jobs SET progress = %s, checkpoint = %s, updated_at = clock_timestamp(),
                     lease_expires_at = clock_timestamp() + (%s * interval '1 second')
                 WHERE {CURRENT_LEASE} AND progress = %s RETURNING id""",
            (step, Jsonb(state), db.settings.job_lease_seconds, *lease_params(claim), step - 1),
        ).fetchone()
        return row is not None


def publish(db: Database, claim: dict, result: dict) -> bool:
    with db.connect() as conn:
        row = conn.execute(
            f"""UPDATE jobs SET status = 'succeeded', progress = 3, checkpoint = '{{}}',
                     lease_id = NULL, lease_expires_at = NULL, updated_at = clock_timestamp()
                 WHERE {CURRENT_LEASE} AND progress = 2 RETURNING owner_id, id""", lease_params(claim),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "INSERT INTO job_results (owner_id, job_id, result) VALUES (%s,%s,%s)",
            (row["owner_id"], row["id"], Jsonb(result)),
        )
        return True


def fail_job(db: Database, claim: dict, code: str) -> None:
    with db.connect() as conn:
        conn.execute(
            f"""UPDATE jobs SET status = 'failed', error_code = %s, lease_id = NULL,
                     lease_expires_at = NULL, updated_at = clock_timestamp()
                 WHERE {CURRENT_LEASE}""", (code, *lease_params(claim)),
        )
