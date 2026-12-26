from decimal import Decimal
from urllib.parse import urlsplit

from .db import lock_owner
from .errors import Problem


def context_valid(conn, owner, book, question):
    if book and not conn.execute("SELECT 1 FROM books WHERE owner_id=%s AND id=%s", (owner, book)).fetchone():
        raise Problem("not_found")
    if question and not conn.execute("SELECT 1 FROM knowledge_nodes WHERE owner_id=%s AND id=%s AND kind='question'",
                                     (owner, question)).fetchone():
        raise Problem("not_found")


def provider_for(db, provider):
    if db.settings.external_provider == "disabled" or provider is None or provider.name != db.settings.external_provider:
        raise Problem("external_disabled")
    return provider


def estimate(provider, query):
    try:
        cost = provider.estimate(query)
    except Exception:
        raise Problem("external_cost") from None
    if (not isinstance(cost, Decimal) or not cost.is_finite() or cost < 0 or cost > Decimal("999999.999999")
            or cost.as_tuple().exponent < -6):
        raise Problem("external_cost")
    return cost


def usage(conn, owner):
    return conn.execute("""SELECT count(*) AS requests,coalesce(sum(estimated_cost),0) AS cost
        FROM external_searches WHERE owner_id=%s AND started_at >=
        (date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')""", (owner,)).fetchone()


def settings(db, owner, provider):
    with db.connect() as conn:
        used = usage(conn, owner)
    return {"provider": db.settings.external_provider, "enabled": provider is not None and
            db.settings.external_provider != "disabled" and provider.name == db.settings.external_provider,
            "request_limit": db.settings.external_requests_per_day, "budget": db.settings.external_daily_budget,
            "used_requests": used["requests"], "used_cost": used["cost"], "period": "UTC day"}


def search_row(conn, owner, item):
    row = conn.execute("SELECT * FROM external_searches WHERE owner_id=%s AND id=%s", (owner, item)).fetchone()
    if not row:
        raise Problem("not_found")
    row.pop("owner_id")
    return row


def preview(db, owner, fields, provider):
    provider = provider_for(db, provider)
    cost = estimate(provider, fields.query)
    with db.connect() as conn:
        lock_owner(conn, owner)
        context_valid(conn, owner, fields.book_id, fields.question_id)
        item = conn.execute("""INSERT INTO external_searches(owner_id,query,provider,book_id,question_id,status,
            estimated_cost,expires_at) VALUES (%s,%s,%s,%s,%s,'pending',%s,clock_timestamp()+interval '5 minutes')
            RETURNING id""", (owner, fields.query, provider.name, fields.book_id, fields.question_id, cost)).fetchone()["id"]
        row = search_row(conn, owner, item)
        used = usage(conn, owner)
    return {**row, "transmitted_fields": ["query"], "request_limit": db.settings.external_requests_per_day,
            "budget": db.settings.external_daily_budget, "used_requests": used["requests"], "used_cost": used["cost"]}


def cancel(db, owner, item):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = search_row(conn, owner, item)
        if row["status"] != "pending":
            raise Problem("external_state")
        conn.execute("UPDATE external_searches SET status='cancelled',completed_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                     (owner, item))
        return search_row(conn, owner, item)


def valid_result(result):
    try:
        url = urlsplit(result["url"])
        return (url.scheme == "https" and url.hostname and url.username is None and url.password is None
                and url.port in (None, 443) and len(result["url"]) <= 2000
                and not any(c.isspace() or ord(c) < 32 for c in result["url"])
                and 0 < len(result["title"]) <= 500 and len(result.get("author") or "") <= 300
                and len(result["excerpt"]) <= 1500 and len(result.get("limitations", "")) <= 1000
                and isinstance(result["fixture"], bool))
    except (KeyError, TypeError, ValueError):
        return False


def execute(db, owner, item, consent, provider):
    if not consent:
        raise Problem("external_consent")
    provider = provider_for(db, provider)
    problem = None
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = search_row(conn, owner, item)
        if row["status"] != "pending" or row["provider"] != provider.name:
            raise Problem("external_state")
        expired = conn.execute("SELECT expires_at<=clock_timestamp() AS expired FROM external_searches WHERE id=%s",
                               (item,)).fetchone()["expired"]
        cost = estimate(provider, row["query"])
        used = usage(conn, owner)
        if expired:
            status, problem = "expired", "external_state"
        elif cost != row["estimated_cost"]:
            status, problem = "cancelled", "external_cost"
        elif used["requests"] >= db.settings.external_requests_per_day or used["cost"] + cost > db.settings.external_daily_budget:
            status, problem = "limited", "external_limit"
        else:
            status = "running"
        conn.execute("""UPDATE external_searches SET status=%s,started_at=CASE WHEN %s='running'
            THEN clock_timestamp() ELSE NULL END WHERE owner_id=%s AND id=%s""", (status, status, owner, item))
    if problem:
        raise Problem(problem)
    try:
        results = provider.search(row["query"])  # Only the explicitly displayed query is transmitted.
        if not isinstance(results, list) or len(results) > 20 or not all(valid_result(r) for r in results):
            raise ValueError("Invalid provider response")
        with db.connect() as conn:
            lock_owner(conn, owner)
            for r in results:
                conn.execute("""INSERT INTO external_materials(owner_id,search_id,title,author,url,excerpt,limitations,fixture,
                    book_id,question_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (owner, item, r["title"], r.get("author"), r["url"], r["excerpt"], r.get("limitations", ""),
                     r["fixture"], row["book_id"], row["question_id"]))
            conn.execute("UPDATE external_searches SET status='succeeded',completed_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                         (owner, item))
    except Exception:
        with db.connect() as conn:
            conn.execute("UPDATE external_searches SET status='failed',completed_at=clock_timestamp() WHERE owner_id=%s AND id=%s",
                         (owner, item))
        raise Problem("external_failed") from None
    return search_detail(db, owner, item)


def search_detail(db, owner, item):
    with db.connect() as conn:
        row = search_row(conn, owner, item)
        row["materials"] = conn.execute("""SELECT * FROM external_materials WHERE owner_id=%s AND search_id=%s
            ORDER BY received_at,id""", (owner, item)).fetchall()
        for material in row["materials"]:
            material.pop("owner_id")
            material["query"] = row["query"]
            material["provider"] = row["provider"]
        return row


def searches(db, owner):
    with db.connect() as conn:
        return conn.execute("""SELECT id,query,provider,status,created_at FROM external_searches
            WHERE owner_id=%s AND status<>'pending' ORDER BY created_at DESC LIMIT 50""", (owner,)).fetchall()


def material_row(conn, owner, item):
    row = conn.execute("""SELECT m.*,s.query,s.provider FROM external_materials m JOIN external_searches s
        ON (s.owner_id,s.id)=(m.owner_id,m.search_id) WHERE m.owner_id=%s AND m.id=%s""", (owner, item)).fetchone()
    if not row:
        raise Problem("not_found")
    row.pop("owner_id")
    return row


def materials(db, owner, query=""):
    with db.connect() as conn:
        return conn.execute("""SELECT m.id,m.title,m.author,m.url,m.excerpt,m.limitations,m.fixture,m.received_at,
            m.state,m.verification,m.note,m.book_id,m.question_id,m.version,s.query,s.provider,s.id AS search_id
            FROM external_materials m JOIN external_searches s ON (s.owner_id,s.id)=(m.owner_id,m.search_id)
            WHERE m.owner_id=%s AND m.state='saved' AND strpos(knowledge_fold(m.title || ' ' || m.note || ' ' || s.query),
                knowledge_fold(%s))>0 ORDER BY m.updated_at DESC,m.id""", (owner, query[:200])).fetchall()


def edit_material(db, owner, item, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = material_row(conn, owner, item)
        if row["version"] != fields.version:
            raise Problem("external_version")
        if fields.state == "saved" and (not fields.reviewed or not fields.note):
            raise Problem("external_review")
        context_valid(conn, owner, fields.book_id, fields.question_id)
        conn.execute("""UPDATE external_materials SET state=%s,verification=%s,note=%s,book_id=%s,question_id=%s,
            version=version+1,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
            (fields.state, "user_reviewed" if fields.state == "saved" and fields.reviewed else "unverified",
             fields.note, fields.book_id, fields.question_id, owner, item))
        return material_row(conn, owner, item)


def remove_material(db, owner, item, version):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = material_row(conn, owner, item)
        if row["version"] != version:
            raise Problem("external_version")
        conn.execute("DELETE FROM external_materials WHERE owner_id=%s AND id=%s", (owner, item))
