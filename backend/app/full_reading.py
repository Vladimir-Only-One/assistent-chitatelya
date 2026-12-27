"""Book-wide, checkpointed reading. No network is used by the local preview or fixture."""
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, StringConstraints, field_validator
from psycopg.types.json import Jsonb

from . import books, jobs, portrait, reading, real_reading_privacy as privacy, work_analysis as work
from .ai_usage import cost, load_price
from .contracts import RequestBody
from .db import consume_request, lock_owner
from .errors import Problem
from .reading_contracts import EssayDraft, Pages
from .reading_verify import SourceVerifier, word_count
from .work_contracts import Genre

MODEL = "gpt-6-luna"
VERSION = "full-reading-1"
CHARS = 2500
MAX_PARTS = 600
INPUT = 16000
OUTPUT = {"part": 1024, "merge": 1024, "essay": 4096, "discussion": 1024}
STYLE = Literal["first_person", "literary"]
Hash = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class PlanRequest(RequestBody):
    goal: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    style: STYLE = "first_person"
    pages: Pages = "1-2"
    genre: Genre = "fiction"
    items: list[privacy.Item] | None = Field(default=None, max_length=6)
    source_essay_id: UUID | None = None
    discussion_id: UUID | None = None


class Launch(RequestBody):
    digest: Hash
    request_key: UUID
    confirmed: Literal[True]
    execution: Literal["fixture", "live"] = "fixture"


class Claim(RequestBody):
    chunk_id: UUID
    quote: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=140)]

    @field_validator("quote", "text")
    @classmethod
    def bounded_bytes(cls, value, info):
        limit = 200 if info.field_name == "quote" else 280
        if len(value.encode()) > limit or any(ord(c) < 32 for c in value):
            raise ValueError("Text exceeds byte limit")
        return value


class Brief(RequestBody):
    summary: Annotated[str, StringConstraints(min_length=1, max_length=280)]
    claims: list[Claim] = Field(min_length=1, max_length=2)

    @field_validator("summary")
    @classmethod
    def bounded_bytes(cls, value):
        if len(value.encode()) > 560 or any(ord(c) < 32 for c in value):
            raise ValueError("Text exceeds byte limit")
        return value


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def source_plan(conn, owner, book):
    row = books.book_row(conn, owner, book)
    if row["status"] != "ready":
        raise Problem("book_not_ready")
    sections = work.sections(conn, owner, book)
    parts = []
    for section in sections:
        for start, end, content in work.split_text(section["content"], CHARS, 0):
            parts.append({"section": str(section["id"]), "start": start, "end": end,
                          "sha256": hashlib.sha256(content.encode()).hexdigest()})
            if len(parts) > MAX_PARTS:
                raise Problem("reading_limit")
    if not parts:
        raise Problem("reading_invalid")
    return row, sections, parts


def graph(parts):
    """All leaves in order, then bounded section and book reductions."""
    steps = [{"kind": "part", "part": i, "children": []} for i in range(len(parts))]
    groups = []
    for i, part in enumerate(parts):
        if not groups or groups[-1][0] != part["section"]:
            groups.append((part["section"], []))
        groups[-1][1].append(i)

    def reduce_nodes(nodes):
        while len(nodes) > 1:
            next_nodes = []
            for start in range(0, len(nodes), 3):
                children = nodes[start:start + 3]
                if len(children) == 1:
                    next_nodes.append(children[0])
                else:
                    next_nodes.append(len(steps))
                    steps.append({"kind": "merge", "children": children})
            nodes = next_nodes
        return nodes[0]

    roots = [reduce_nodes(nodes) for _, nodes in groups]
    root = reduce_nodes(roots)
    steps.append({"kind": "essay", "children": [root]})
    return steps


def candidates(conn, owner, goal, sections):
    terms = reading.words(goal + " " + " ".join((s["heading"] or "") for s in sections))
    book_terms = reading.words(" ".join(s["content"] for s in sections))
    result, excluded = [], Counter()
    for item in portrait.list_items(conn, owner, view="all"):
        reason = privacy.item_reason(conn, owner, item)
        if reason:
            excluded[reason] += 1
            continue
        item_terms = reading.words(item["content"])
        primary, in_book = len(terms & item_terms), len(book_terms & item_terms)
        overlap = primary * 3 + in_book
        if overlap:
            result.append({"id": str(item["id"]), "version": item["version"], "text": item["content"],
                           "kind": item["kind"], "origin": item["origin"], "confirmation": item["confirmation"],
                           "reason": "Совпадение слов с целью, заголовками или текстом книги", "score": overlap})
    return sorted(result, key=lambda x: (-x["score"], x["id"]))[:50], dict(excluded)


def plan_data(conn, owner, book, fields):
    row, sections, parts = source_plan(conn, owner, book)
    suggested, excluded = candidates(conn, owner, fields.goal, sections)
    if fields.items is None:
        selected = suggested[:6]
    else:
        allowed = {i["id"]: i for i in suggested}
        selected, seen = [], set()
        for choice in fields.items:
            item = allowed.get(str(choice.id))
            if not item or item["version"] != choice.version or str(choice.id) in seen:
                raise Problem("reading_context")
            selected.append(item)
            seen.add(str(choice.id))
    if fields.source_essay_id:
        old = reading.row_for(conn, owner, book, fields.source_essay_id)
        if old["status"] != "ready":
            raise Problem("conflict")
    if fields.discussion_id:
        if not fields.source_essay_id or not discussion_link(conn, owner, fields.source_essay_id, fields.discussion_id):
            raise Problem("not_found")
    steps = graph(parts)
    price_version, cap, rates = load_price(MODEL, "responses")
    if cap < INPUT:
        raise Problem("ai_policy")
    reserve = sum((cost(INPUT, OUTPUT[s["kind"]], 0, rates) for s in steps), Decimal(0))
    data = {"version": VERSION, "book": str(book), "book_version": row["version"],
            "book_sha256": row["sha256"], "text_hash": work.text_hash(sections), "parts": parts,
            "steps": steps, "context": selected, "goal": fields.goal, "style": fields.style,
            "pages": fields.pages, "genre": fields.genre, "source_essay_id": str(fields.source_essay_id) if fields.source_essay_id else None,
            "discussion_id": str(fields.discussion_id) if fields.discussion_id else None,
            "model": MODEL, "input_limit": INPUT, "output_limits": OUTPUT, "price_version": price_version,
            "price_fingerprint": digest({k: str(v) for k, v in rates.items()}),
            "reserve_usd": str(reserve), "categories": ["весь текст книги по частям", "выбранные высказывания",
                                                       "промежуточные выводы", "цель чтения"], "exclusions": excluded}
    data["blockers"] = preflight(data, sections)
    return data, suggested


def preflight(data, sections):
    """Check known source sizes and conservative bounds for generated intermediates."""
    from . import ai_usage
    from .full_reading_transport import request
    texts = {str(s["id"]): s["content"] for s in sections}
    def size(kind, inp):
        return len(ai_usage.canonical("full_reading", MODEL, request(kind, inp), OUTPUT[kind])) + 4096
    blockers = []
    for i, part in enumerate(data["parts"]):
        source = {"id": str(UUID(int=1)), "text": texts[part["section"]][part["start"]:part["end"]],
                  "section": part["section"], "start": part["start"], "end": part["end"]}
        if size("part", {"step": i, "kind": "part", "genre": data["genre"], "source": source}) > INPUT:
            blockers.append("Часть " + str(i + 1) + " превышает предел входа.")
    sample = {"summary": "я" * 280, "claims": [{"chunk_id": str(UUID(int=1)),
              "quote": "я" * 100, "text": "я" * 140} for _ in range(2)]}
    if size("merge", {"step": 9999, "kind": "merge", "genre": data["genre"], "children": [sample] * 3}) > INPUT:
        blockers.append("Промежуточное объединение может превысить предел входа.")
    context = [{k: item[k] for k in ("id", "version", "text", "kind", "origin", "confirmation")}
               for item in data["context"]]
    essay = {"step": 9999, "kind": "essay", "genre": data["genre"], "children": [sample],
             "sources": [{"id": str(UUID(int=i + 1)), "text": "я" * 100} for i in range(6)],
             "sample_summaries": ["я" * 280] * 6, "context": context,
             "goal": data["goal"], "style": data["style"], "pages": data["pages"]}
    if size("essay", essay) > INPUT:
        blockers.append("Выбранный контекст может превысить предел эссе. Сократите выбор.")
    return blockers


def discussion_link(conn, owner, essay, reference):
    return conn.execute("""SELECT 1 FROM discussion_links WHERE owner_id=%s AND essay_id=%s AND session_id=%s
        UNION ALL SELECT 1 FROM full_reading_discussion_turns
        WHERE owner_id=%s AND essay_id=%s AND id=%s AND state='ready' LIMIT 1""",
        (owner, essay, reference, owner, essay, reference)).fetchone()


def prepare(db, owner, book, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        data, suggested = plan_data(conn, owner, book, fields)
        plan = uuid4()
        data["plan_id"] = str(plan)
        stamp = digest(data)
        conn.execute("""INSERT INTO full_reading_plans(id,owner_id,book_id,digest,snapshot,expires_at,state)
            VALUES (%s,%s,%s,%s,%s,clock_timestamp()+interval '30 minutes','prepared')""",
            (plan, owner, book, stamp, Jsonb(data)))
        for item in data["context"]:
            conn.execute("INSERT INTO full_reading_items VALUES (%s,%s,%s)", (owner, plan, UUID(item["id"])))
        for section in dict.fromkeys(p["section"] for p in data["parts"]):
            conn.execute("INSERT INTO full_reading_sections VALUES (%s,%s,%s,%s)", (owner, plan, book, UUID(section)))
        return {"id": plan, "digest": stamp, "snapshot": data, "suggested": suggested,
                "external_enabled": False, "state": "prepared"}


def plan_row(conn, owner, plan, locked=False):
    row = conn.execute("SELECT *,expires_at>clock_timestamp() AS fresh FROM full_reading_plans "
                       "WHERE owner_id=%s AND id=%s" + (" FOR UPDATE" if locked else ""), (owner, plan)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def validate(conn, row, *, expiry=True):
    data = row["snapshot"]
    if digest(data) != row["digest"] or expiry and not row["fresh"]:
        raise Problem("privacy_stale")
    if (data["version"] != VERSION or data["model"] != MODEL or data["input_limit"] != INPUT
            or data["output_limits"] != OUTPUT):
        raise Problem("privacy_stale")
    price_version, _, rates = load_price(MODEL, "responses")
    if price_version != data["price_version"] or digest({k: str(v) for k, v in rates.items()}) != data["price_fingerprint"]:
        raise Problem("privacy_stale")
    book, sections, parts = source_plan(conn, row["owner_id"], row["book_id"])
    if (book["version"] != data["book_version"] or book["sha256"] != data["book_sha256"]
            or work.text_hash(sections) != data["text_hash"] or parts != data["parts"]):
        raise Problem("privacy_stale")
    for item in data["context"]:
        current = portrait.get_item(conn, row["owner_id"], UUID(item["id"]))
        if current["version"] != item["version"] or current["content"] != item["text"] or privacy.item_reason(
                conn, row["owner_id"], current):
            raise Problem("privacy_stale")
    if data["source_essay_id"]:
        reading.row_for(conn, row["owner_id"], row["book_id"], UUID(data["source_essay_id"]))
    if data["discussion_id"] and not discussion_link(conn, row["owner_id"], UUID(data["source_essay_id"]),
                                                    UUID(data["discussion_id"])):
        raise Problem("privacy_stale")
    return sections


def detail(db, owner, plan):
    with db.connect() as conn:
        row = plan_row(conn, owner, plan)
        counts = conn.execute("""SELECT count(*) FILTER (WHERE state='done') AS done,
            count(*) FILTER (WHERE state IN ('sending','unknown')) AS uncertain
            FROM full_reading_steps WHERE owner_id=%s AND plan_id=%s""", (owner, plan)).fetchone()
        progress = conn.execute("""SELECT position,state FROM full_reading_steps
            WHERE owner_id=%s AND plan_id=%s ORDER BY position""", (owner, plan)).fetchall()
        failure = conn.execute("SELECT error_code FROM reading_essays WHERE owner_id=%s AND id=%s",
                               (owner, row["essay_id"])).fetchone() if row["essay_id"] else None
        usage = conn.execute("""SELECT count(*) AS requests,coalesce(sum(input_tokens),0) AS input_tokens,
            coalesce(sum(output_tokens),0) AS output_tokens,coalesce(sum(estimated_usage_usd),0) AS estimated_usd,
            coalesce(sum(accounted_usd),0) AS accounted_usd FROM ai_usage
            WHERE scope_book_id=%s AND scope_digest=%s AND status<>'cancelled'""",
            (row["book_id"], row["digest"])).fetchone()
        try:
            live_approval(db.settings, row)
            live_available = True
        except Problem:
            live_available = False
        return {k: row[k] for k in ("id", "digest", "state", "essay_id", "expires_at")} | {
            "snapshot": row["snapshot"], "live_available": live_available, "progress": progress,
            "error_code": failure["error_code"] if failure else None, "usage": usage, **counts}


def purge(db):
    with db.connect() as conn:
        conn.execute("""DELETE FROM full_reading_plans WHERE state='revoked'
            OR (state='prepared' AND expires_at<=clock_timestamp())""")
        conn.execute("""DELETE FROM full_reading_discussion_turns
            WHERE state IN ('prepared','failed') AND expires_at<=clock_timestamp()""")


class Approval(RequestBody):
    version: Literal["full-reading-approval-1"]
    plan_digest: Hash
    owner: UUID
    model: Literal["gpt-6-luna"]
    expires_at: datetime
    budget_usd: Decimal = Field(gt=0)
    rights_confirmed: Literal[True]
    categories_confirmed: Literal[True]
    retention_reviewed: Literal[True]
    project_settings_reviewed: Literal[True]
    privacy_change_approved: Literal[True]
    privacy_decision_reference: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    retention_notes: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


def live_approval(settings, row):
    """A separate owner decision is mandatory. The existing privacy policy stays in force."""
    from .ai_usage import load_policy
    if not settings.ai_external_enabled or not settings.full_reading_approval_file:
        raise Problem("ai_policy")
    try:
        raw = settings.full_reading_approval_file.read_bytes()
        if len(raw) > 16384:
            raise ValueError()
        approval = Approval.model_validate_json(raw)
        if (approval.plan_digest != row["digest"] or approval.owner != row["owner_id"]
                or approval.model != row["snapshot"]["model"] or approval.expires_at.tzinfo is None
                or approval.expires_at <= datetime.now(timezone.utc)
                or approval.budget_usd < Decimal(row["snapshot"]["reserve_usd"])):
            raise ValueError()
        policy, _ = load_policy(settings)
        if (not policy.pilot_id.startswith("full-reading-") or policy.budget_usd > approval.budget_usd
                or policy.budget_usd < Decimal(row["snapshot"]["reserve_usd"])):
            raise ValueError()
        if policy.max_requests < len(row["snapshot"]["steps"]):
            raise ValueError()
        if not any(p.operation == "full_reading" and p.model == MODEL and row["digest"] in p.payload_hashes
                   and p.max_input_tokens >= INPUT and p.max_output_tokens >= max(OUTPUT.values())
                   and p.max_cost_usd >= max(cost(INPUT, n, 0, load_price(MODEL, "responses")[2])
                                              for n in OUTPUT.values()) for p in policy.permissions):
            raise ValueError()
        return approval
    except (OSError, ValueError):
        raise Problem("ai_policy") from None


def launch(db, owner, plan, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = plan_row(conn, owner, plan, locked=True)
        if row["request_key"] == fields.request_key and row["essay_id"]:
            if row["digest"] != fields.digest or row["execution"] != fields.execution:
                raise Problem("request_key_conflict")
            return {"essay_id": row["essay_id"], "state": row["state"]}
        if row["state"] != "prepared" or row["digest"] != fields.digest:
            raise Problem("privacy_stale")
        sections = validate(conn, row)
        if row["snapshot"]["blockers"]:
            raise Problem("ai_budget")
        if fields.execution == "live":
            live_approval(db.settings, row)
        data = row["snapshot"]
        jobs.job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        if conn.execute("SELECT 1 FROM reading_essays WHERE owner_id=%s AND request_key=%s",
                        (owner, fields.request_key)).fetchone():
            raise Problem("request_key_conflict")
        run, essay = uuid4(), uuid4()
        version = conn.execute("SELECT coalesce(max(version),0)+1 AS n FROM work_runs WHERE owner_id=%s AND book_id=%s",
                               (owner, row["book_id"])).fetchone()["n"]
        config = {"provider": "fixture", "genre": data["genre"], "chunk_size": CHARS, "overlap": 0,
                  "algorithm": VERSION, "prompt": VERSION, "language": "ru",
                  "analysis_model": MODEL if fields.execution == "live" else "fixture-full-reading-v1",
                  "analysis_provider": "openai" if fields.execution == "live" else "fixture",
                  "embedding_model": "fixture-concepts-v1", "dimensions": db.settings.work_embedding_dimensions,
                  "max_requests": db.settings.work_max_requests}
        conn.execute("""INSERT INTO work_runs(id,owner_id,book_id,version,text_hash,config_hash,settings,status,phase)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'running','analyze')""",
            (run, owner, row["book_id"], version, data["text_hash"], digest(config), Jsonb(config)))
        by_section = {str(s["id"]): s["content"] for s in sections}
        for i, part in enumerate(data["parts"]):
            content = by_section[part["section"]][part["start"]:part["end"]]
            conn.execute("""INSERT INTO work_chunks(id,owner_id,book_id,run_id,section_id,position,
                start_char,end_char,content) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (uuid5(run, str(i)), owner, row["book_id"], run, UUID(part["section"]), i,
                 part["start"], part["end"], content))
        job = conn.execute("""INSERT INTO jobs(owner_id,request_key,type,params,max_attempts)
            VALUES (%s,%s,'essay',%s,%s) RETURNING id""",
            (owner, uuid4(), Jsonb({"essay_id": str(essay), "book_id": str(row["book_id"])}),
             db.settings.jobs_max_attempts)).fetchone()["id"]
        settings = {"goal": data["goal"], "mode": "moderate" if data["context"] else "neutral",
                    "pages": data["pages"], "language": "ru", "generator": VERSION,
                    "style": data["style"], "run_version": version, "text_hash": data["text_hash"],
                    "analysis_config_hash": digest(config), "plan_id": str(plan), "model": MODEL,
                    "book_version": data["book_version"], "book_sha256": data["book_sha256"],
                    "plan_digest": row["digest"], "execution": fields.execution,
                    "price_version": data["price_version"], "genre": data["genre"],
                    "discussion_id": data["discussion_id"]}
        conn.execute("""INSERT INTO reading_essays(id,owner_id,book_id,run_id,job_id,request_key,request_hash,
            settings,status,phase,source_essay_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued','context',%s)""",
            (essay, owner, row["book_id"], run, job, fields.request_key, row["digest"], Jsonb(settings),
             UUID(data["source_essay_id"]) if data["source_essay_id"] else None))
        for item in data["context"]:
            conn.execute("INSERT INTO reading_context VALUES (%s,%s,%s,%s,%s)",
                         (owner, essay, UUID(item["id"]), item["version"], Jsonb(item | {
                             "content": item["text"]})))
        # Execution is kept outside the signed snapshot.
        conn.execute("""UPDATE full_reading_plans SET state='confirmed',essay_id=%s,run_id=%s,job_id=%s,
            request_key=%s,execution=%s,expires_at=clock_timestamp()+interval '24 hours' WHERE id=%s""",
            (essay, run, job, fields.request_key, fields.execution, plan))
        for i in range(len(data["steps"])):
            conn.execute("INSERT INTO full_reading_steps(owner_id,plan_id,position,state) VALUES (%s,%s,%s,'pending')",
                         (owner, plan, i))
        return {"essay_id": essay, "state": "confirmed"}


def control(db, owner, plan, action):
    if action == "revoke":
        # Stop dispatch first, even if the deletion journal is temporarily unavailable.
        with db.connect() as conn:
            lock_owner(conn, owner)
            row = plan_row(conn, owner, plan, locked=True)
            if row["state"] == "ready":
                raise Problem("conflict")
            conn.execute("UPDATE full_reading_plans SET state='revoked' WHERE id=%s", (plan,))
            conn.execute("""UPDATE full_reading_steps SET state=%s,updated_at=clock_timestamp()
                WHERE owner_id=%s AND plan_id=%s AND state='sending'""",
                ("unknown" if row["execution"] == "live" else "pending", owner, plan))
            if row["job_id"]:
                conn.execute("""UPDATE jobs SET status='cancelled',lease_id=NULL,lease_expires_at=NULL,
                    updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s AND status IN ('queued','running')""",
                    (owner, row["job_id"]))
                conn.execute("""UPDATE reading_essays SET status='failed',error_code='conflict'
                    WHERE owner_id=%s AND id=%s AND status<>'ready'""", (owner, row["essay_id"]))
        try:
            with db.connect() as conn:
                conn.execute("DELETE FROM full_reading_plans WHERE owner_id=%s AND id=%s AND state='revoked'",
                             (owner, plan))
        except Problem as error:
            if error.code != "privacy_journal_unavailable":
                raise
            return {"state": "revoked", "cleanup_pending": True}
        return {"state": "revoked", "cleanup_pending": False}
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = plan_row(conn, owner, plan, locked=True)
        if action == "pause":
            if row["state"] not in ("confirmed", "running"):
                raise Problem("conflict")
            conn.execute("UPDATE full_reading_plans SET state='paused' WHERE id=%s", (plan,))
        elif action == "resume":
            if row["state"] != "paused" or conn.execute("""SELECT 1 FROM full_reading_steps
                WHERE owner_id=%s AND plan_id=%s AND state IN ('sending','unknown')""", (owner, plan)).fetchone():
                raise Problem("ai_usage_unknown")
            validate(conn, row)
            if row["execution"] == "live":
                live_approval(db.settings, row)
            conn.execute("UPDATE full_reading_plans SET state='confirmed' WHERE id=%s", (plan,))
            conn.execute("""UPDATE jobs SET status='queued',attempts=0,error_code=NULL,lease_id=NULL,
                lease_expires_at=NULL,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, row["job_id"]))
            conn.execute("UPDATE reading_essays SET status='queued' WHERE owner_id=%s AND id=%s", (owner, row["essay_id"]))
        else:
            raise Problem("invalid_request")
        if action == "pause" and row["job_id"]:
            conn.execute("""UPDATE full_reading_steps SET state=%s,updated_at=clock_timestamp()
                WHERE owner_id=%s AND plan_id=%s AND state='sending'""",
                ("unknown" if row["execution"] == "live" else "pending", owner, plan))
            conn.execute("""UPDATE jobs SET status='cancelled',lease_id=NULL,lease_expires_at=NULL,
                updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s AND status IN ('queued','running')""",
                (owner, row["job_id"]))
            conn.execute("""UPDATE reading_essays SET status='failed',error_code='conflict',
                updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s AND status<>'ready'""",
                (owner, row["essay_id"]))
            conn.execute("""UPDATE work_runs SET status='failed',error_code='conflict',
                updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s AND status<>'ready'""",
                (owner, row["run_id"]))
        if action == "resume":
            conn.execute("""UPDATE work_runs SET status='running',error_code=NULL,updated_at=clock_timestamp()
                WHERE owner_id=%s AND id=%s""", (owner, row["run_id"]))
        return {"state": {"revoke": "revoked", "pause": "paused", "resume": "confirmed"}[action]}


def step_input(index, step, steps, chunks, data):
    base = {"step": index, "kind": step["kind"], "genre": data["genre"]}
    if step["kind"] == "part":
        chunk = chunks[step["part"]]
        return base | {"source": {"id": str(chunk["id"]), "text": chunk["content"],
                                 "section": str(chunk["section_id"]), "start": chunk["start_char"],
                                 "end": chunk["end_char"]}}
    children = [steps[i]["result"] for i in step["children"]]
    if any(not c for c in children):
        raise Problem("reading_invalid")
    if step["kind"] == "merge":
        return base | {"children": children}
    leaves = [i for i, spec in enumerate(data["steps"]) if spec["kind"] == "part"]
    if len(leaves) > 6:
        leaves = [leaves[round(i * (len(leaves) - 1) / 5)] for i in range(6)]
    samples = [steps[i]["result"] for i in leaves]
    ids = list(dict.fromkeys(sample["claims"][0]["chunk_id"] for sample in samples))
    by_id = {str(c["id"]): c for c in chunks}
    sources = [{"id": i, "text": by_id[i]["content"]} for i in ids]
    # The book-wide reduction carries only short verified quotations.
    for source in sources:
        quote = next(c["quote"] for sample in samples for c in sample["claims"] if c["chunk_id"] == source["id"])
        source["text"] = quote
    context = [{k: item[k] for k in ("id", "version", "text", "kind", "origin", "confirmation")}
               for item in data["context"]]
    return base | {"children": children, "sources": sources, "sample_summaries": [s["summary"] for s in samples], "context": context,
                   "goal": data["goal"], "style": data["style"], "pages": data["pages"]}


def process(db, claim, transport=None):
    from . import ai_usage
    from .full_reading_transport import FixtureTransport, OpenAITransport, request
    from .work_contracts import WorkModel

    owner = claim["owner_id"]
    essay_id = UUID(claim["params"]["essay_id"])

    def current(conn):
        essay = reading.fence(conn, claim)
        if not essay:
            return None, None
        row = conn.execute("""SELECT *,expires_at>clock_timestamp() AS fresh FROM full_reading_plans
            WHERE owner_id=%s AND essay_id=%s FOR UPDATE""", (owner, essay_id)).fetchone()
        if not row or row["state"] not in ("confirmed", "running"):
            return None, None
        validate(conn, row)
        return essay, row

    active_position = None
    live = False
    try:
        while True:
            with db.connect() as conn:
                essay, row = current(conn)
                if not row:
                    return
                live = row["execution"] == "live"
                if live:
                    live_approval(db.settings, row)
                data = row["snapshot"]
                steps = conn.execute("""SELECT * FROM full_reading_steps WHERE owner_id=%s AND plan_id=%s
                    ORDER BY position""", (owner, row["id"])).fetchall()
                if claim.get("reclaimed") and not live:
                    conn.execute("""UPDATE full_reading_steps SET state='pending',updated_at=clock_timestamp()
                        WHERE owner_id=%s AND plan_id=%s AND state='sending'""", (owner, row["id"]))
                    for step in steps:
                        if step["state"] == "sending":
                            step["state"] = "pending"
                if claim.get("reclaimed") and live and not any(s["state"] in ("sending", "unknown") for s in steps):
                    conn.execute("UPDATE full_reading_plans SET state='paused' WHERE id=%s", (row["id"],))
                    conn.execute("""UPDATE jobs SET status='cancelled',lease_id=NULL,lease_expires_at=NULL
                        WHERE owner_id=%s AND id=%s""", (owner, claim["id"]))
                    conn.execute("""UPDATE reading_essays SET status='failed',error_code='job_interrupted'
                        WHERE owner_id=%s AND id=%s""", (owner, essay_id))
                    return
                if len(steps) != len(data["steps"]):
                    raise Problem("reading_invalid")
                if any(s["state"] in ("sending", "unknown") for s in steps):
                    raise Problem("ai_usage_unknown")
                index = next((i for i, s in enumerate(steps) if s["state"] != "done"), None)
                if index is None:
                    raise Problem("reading_invalid")
                spec = data["steps"][index]
                chunks = work.chunk_rows(conn, work.run_row(conn, owner, row["book_id"], row["run_id"]))
                inp = step_input(index, spec, steps, chunks, data)
                payload = request(spec["kind"], inp)
                if len(ai_usage.canonical("full_reading", MODEL, payload, OUTPUT[spec["kind"]])) + 4096 > INPUT:
                    raise Problem("ai_budget")
                conn.execute("UPDATE full_reading_plans SET state='running' WHERE id=%s", (row["id"],))
                conn.execute("""UPDATE reading_essays SET status='running',phase='generate',
                    updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, essay_id))
                conn.execute("""UPDATE full_reading_steps SET state='sending',updated_at=clock_timestamp()
                    WHERE owner_id=%s AND plan_id=%s AND position=%s""", (owner, row["id"], index))
                plan_id, stamp = row["id"], row["digest"]
                active_position = index

            def check():
                with db.connect() as conn:
                    _, fresh = current(conn)
                    if not fresh or fresh["id"] != plan_id or fresh["digest"] != stamp:
                        raise Problem("ai_policy")
                    live_approval(db.settings, fresh)

            adapter = transport or (OpenAITransport(db.settings) if live else FixtureTransport())
            output = adapter.call(spec["kind"], payload, plan_digest=stamp, check=check, book_id=row["book_id"])
            if spec["kind"] != "essay":
                brief = Brief.model_validate(output)
                allowed = ({inp["source"]["id"]} if spec["kind"] == "part" else
                           {c["chunk_id"] for child in inp["children"] for c in child["claims"]})
                texts = {str(c["id"]): c["content"] for c in chunks}
                if any(str(c.chunk_id) not in allowed or c.quote not in texts[str(c.chunk_id)] for c in brief.claims):
                    raise Problem("reading_invalid")
                output = brief.model_dump(mode="json")
            else:
                draft = EssayDraft.model_validate(output)
                allowed = {s["id"] for s in inp["sources"]}
                if any(str(s) not in allowed for p in draft.paragraphs for s in p.sources) or any(
                        n.chunk_id and str(n.chunk_id) not in allowed for n in draft.notes):
                    raise Problem("reading_invalid")
                if data["context"] and not any(n.kind == "personal" for n in draft.notes):
                    raise Problem("reading_invalid")
                with db.connect() as conn:
                    material = reading.material(conn, essay)
                metrics = SourceVerifier().verify(draft, material)
                output = draft.model_dump(mode="json") | metrics
            with db.connect() as conn:
                _, fresh = current(conn)
                if not fresh:
                    return
                conn.execute("""UPDATE full_reading_steps SET state='done',result=%s,updated_at=clock_timestamp()
                    WHERE owner_id=%s AND plan_id=%s AND position=%s""", (Jsonb(output), owner, plan_id, index))
                if spec["kind"] == "part":
                    from .work_adapters import FixtureEmbeddings
                    chunk = chunks[spec["part"]]
                    vector = FixtureEmbeddings(db.settings.work_embedding_dimensions).embed(chunk["content"])
                    analysis = {"summary": output["summary"], "claims": [c | {"kind": "interpretation"} for c in output["claims"]],
                                "limitation": "Последовательный анализ части."}
                    conn.execute("""UPDATE work_chunks SET embedding=%s,analysis=%s
                        WHERE owner_id=%s AND id=%s""", (vector, Jsonb(analysis), owner, chunk["id"]))
                    if work.vector_column(conn):
                        encoded = "[" + ",".join(str(v) for v in vector) + "]"
                        conn.execute("""UPDATE work_chunks SET embedding_vector=%s::public.vector
                            WHERE owner_id=%s AND id=%s""", (encoded, owner, chunk["id"]))
                conn.execute(f"""UPDATE jobs SET progress=least(2,%s),updated_at=clock_timestamp()
                    WHERE {jobs.CURRENT_LEASE}""", (index + 1, *jobs.lease_params(claim)))
                if spec["kind"] == "essay":
                    root = steps[spec["children"][0]]["result"]
                    model = WorkModel.model_validate({"summary": root["summary"], "themes": [],
                        "claims": [c | {"kind": "interpretation"} for c in root["claims"]],
                        "connections": [], "limitations": ["Сводка сжата из последовательного анализа частей."]})
                    conn.execute("""UPDATE work_runs SET status='ready',phase='complete',result=%s,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                        (Jsonb(model.model_dump(mode="json")), owner, row["run_id"]))
                    conn.execute("""UPDATE reading_essays SET status='ready',phase='complete',result=%s,
                        error_code=NULL,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                        (Jsonb(output), owner, essay_id))
                    conn.execute("UPDATE full_reading_plans SET state='ready' WHERE id=%s", (plan_id,))
                    conn.execute("""UPDATE jobs SET status='succeeded',progress=3,lease_id=NULL,lease_expires_at=NULL,
                        updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""", (owner, claim["id"]))
                    return
            active_position = None
    except Exception as error:
        with db.connect() as conn:
            row = conn.execute("""SELECT * FROM full_reading_plans WHERE owner_id=%s AND essay_id=%s FOR UPDATE""",
                               (owner, essay_id)).fetchone()
            if row and row["state"] in ("confirmed", "running"):
                uncertain = live and (active_position is not None or any(s["state"] == "sending" for s in
                    conn.execute("SELECT state FROM full_reading_steps WHERE owner_id=%s AND plan_id=%s",
                                 (owner, row["id"])).fetchall()))
                if uncertain:
                    conn.execute("""UPDATE full_reading_steps SET state='unknown',updated_at=clock_timestamp()
                        WHERE owner_id=%s AND plan_id=%s AND state='sending'""", (owner, row["id"]))
                if active_position is not None:
                    conn.execute("""UPDATE full_reading_steps SET state=%s,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND plan_id=%s AND position=%s AND state='sending'""",
                        ("unknown" if uncertain else "pending", owner, row["id"], active_position))
                conn.execute("UPDATE full_reading_plans SET state=%s WHERE id=%s",
                             ("unknown" if uncertain else "failed", row["id"]))
                conn.execute("""UPDATE work_runs SET status='failed',error_code=%s,updated_at=clock_timestamp()
                    WHERE owner_id=%s AND id=%s""", ("ai_usage_unknown" if uncertain else "reading_invalid", owner, row["run_id"]))
        if isinstance(error, Problem):
            raise
        raise Problem("reading_invalid") from None
