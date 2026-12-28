"""Read-only views of the OpenAI ledger. Monetary values stay decimal strings."""

from . import books
from .errors import Problem

PAGE_SIZE = 50


def report(db, owner, book_id=None, page=0):
    with db.connect() as conn:
        if book_id is not None:
            books.book_row(conn, owner, book_id)
        elif not conn.execute("SELECT 1 FROM users WHERE id=%s AND username='local-test'", (owner,)).fetchone():
            raise Problem("not_found")
        # Unlinked entries belong to the local installation, not to any book.
        # The current application exposes only the local profile.
        where = "scope_book_id IS NULL" if book_id is None else "scope_book_id = %s"
        params = () if book_id is None else (book_id,)
        totals = conn.execute(f"""SELECT
            count(*) FILTER (WHERE status='succeeded') AS completed,
            count(*) FILTER (WHERE status='unknown') AS unknown,
            count(*) FILTER (WHERE status='reserved') AS pending,
            count(*) AS history_count,
            coalesce(sum(accounted_usd) FILTER (WHERE status <> 'cancelled'), 0) AS accounted,
            coalesce(sum(accounted_usd) FILTER (WHERE status IN ('unknown','reserved')), 0) AS provisional,
            sum(estimated_usage_usd) FILTER (WHERE status <> 'cancelled') AS estimated,
            count(*) FILTER (WHERE status <> 'cancelled' AND estimated_usage_usd IS NULL) AS missing_estimates
            FROM ai_usage WHERE {where}""", params).fetchone()
        rows = conn.execute(f"""SELECT id, created_at, model, operation, status, input_tokens,
            output_tokens, cached_tokens, estimated_usage_usd,
            CASE WHEN status <> 'cancelled' THEN accounted_usd END AS accounted_usd
            FROM ai_usage WHERE {where} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
            (*params, PAGE_SIZE, page * PAGE_SIZE)).fetchall()
    def money(value):
        return format(value, "f") if value is not None else None
    return {
        "completed": totals["completed"], "unknown": totals["unknown"], "pending": totals["pending"],
        "history_count": totals["history_count"], "page": page, "page_size": PAGE_SIZE,
        "accounted_usd": money(totals["accounted"]), "provisional_usd": money(totals["provisional"]),
        "estimated_usd": money(totals["estimated"]), "missing_estimates": totals["missing_estimates"],
        "history": [{**row, "estimated_usage_usd": money(row["estimated_usage_usd"]),
                     "accounted_usd": money(row["accounted_usd"])} for row in rows],
    }
