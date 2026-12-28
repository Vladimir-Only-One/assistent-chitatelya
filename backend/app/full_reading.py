"""Book-wide, checkpointed reading. No network is used by the local preview or fixture."""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, StringConstraints, ValidationError, field_validator
from psycopg.types.json import Jsonb

from . import books, jobs, portrait, reading, real_reading_privacy as privacy, work_analysis as work
from .ai_usage import cost, load_price
from .contracts import RequestBody
from .db import consume_request, lock_owner
from .errors import Problem
from .reading_contracts import EssayDraft, Pages
from .reading_verify import SourceValidationError, SourceVerifier, word_count
from .work_contracts import Genre

MODEL = "gpt-6-luna"
VERSION = "full-reading-9"
CHARS = 2500
MAX_PARTS = 600
INPUT = 16000
BUDGET_USD = Decimal("5.00")
OUTPUT = {"part": 50000, "merge": 50000, "essay": 50000, "discussion": 1024}
STYLE = Literal["first_person", "literary"]
Hash = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ChapterRange(RequestBody):
    start_id: UUID
    end_id: UUID


class PlanRequest(RequestBody):
    goal: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    style: STYLE = "first_person"
    pages: Pages = "1-2"
    genre: Genre = "fiction"
    items: list[privacy.Item] | None = Field(default=None, max_length=6)
    source_essay_id: UUID | None = None
    discussion_id: UUID | None = None
    chapter_range: ChapterRange | None = None


class Launch(RequestBody):
    digest: Hash
    request_key: UUID
    confirmed: Literal[True]
    execution: Literal["fixture", "live"] = "fixture"
    demo_consent: bool = False


class FinalRequest(RequestBody):
    pages: Pages | None = None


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


class InvalidReadingOutput(Problem):
    """Only fixed reason codes are persisted. Model text is never included."""
    def __init__(self, reason, code="reading_invalid"):
        super().__init__(code, validation_reason=reason)


def validate_brief(output, kind, inp, chunks):
    try:
        brief = Brief.model_validate(output)
    except ValidationError:
        raise InvalidReadingOutput("schema") from None
    texts = {str(c["id"]): c["content"] for c in chunks}
    pairs = ({(inp["source"]["id"], q) for q in inp.get("quote_options", [])}
             if kind == "part" else
             {(c["chunk_id"], c["quote"]) for child in inp["children"] for c in child["claims"]})
    allowed = {i for i, _ in pairs}
    for claim in brief.claims:
        chunk_id = str(claim.chunk_id)
        if chunk_id not in allowed or chunk_id not in texts:
            raise InvalidReadingOutput("source_id")
        if (chunk_id, claim.quote) not in pairs or claim.quote not in texts[chunk_id]:
            raise InvalidReadingOutput("quote")
    return brief


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def chapters(conn, owner, book):
    books.book_row(conn, owner, book)
    return conn.execute("""SELECT id,position,heading FROM book_sections
        WHERE owner_id=%s AND book_id=%s ORDER BY position""", (owner, book)).fetchall()


def source_plan(conn, owner, book, chapter_range=None):
    row = books.book_row(conn, owner, book)
    if row["status"] != "ready":
        raise Problem("book_not_ready")
    if chapter_range:
        catalog = chapters(conn, owner, book)
        positions = {str(s["id"]): s["position"] for s in catalog}
        start, end = positions.get(str(chapter_range["start_id"])), positions.get(str(chapter_range["end_id"]))
        if start is None or end is None or start > end:
            raise Problem("invalid_request")
        # Fetch content only for the selected inclusive range.
        sections = conn.execute("""SELECT id,position,heading,page_number,content FROM book_sections
            WHERE owner_id=%s AND book_id=%s AND position BETWEEN %s AND %s ORDER BY position""",
            (owner, book, start, end)).fetchall()
    else:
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
    selection = fields.chapter_range.model_dump(mode="json") if fields.chapter_range else None
    row, sections, parts = source_plan(conn, owner, book, selection)
    scope = ({"start_id": str(sections[0]["id"]), "end_id": str(sections[-1]["id"]),
              "start_position": sections[0]["position"], "end_position": sections[-1]["position"],
              "start_heading": sections[0]["heading"], "end_heading": sections[-1]["heading"]}
             if selection else None)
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
            "steps": steps, "planned_requests": len(steps), "reused_steps": 0, "chapter_range": scope,
            "context": selected, "goal": fields.goal, "style": fields.style,
            "pages": fields.pages, "genre": fields.genre, "source_essay_id": str(fields.source_essay_id) if fields.source_essay_id else None,
            "discussion_id": str(fields.discussion_id) if fields.discussion_id else None,
            "model": MODEL, "input_limit": INPUT, "output_limits": OUTPUT, "price_version": price_version,
            "price_fingerprint": digest({k: str(v) for k, v in rates.items()}),
            "reserve_usd": str(reserve), "budget_usd": str(BUDGET_USD), "categories": ["текст выбранных глав по частям" if scope else "весь текст книги по частям", "выбранные высказывания",
                                                       "промежуточные выводы", "цель чтения"], "exclusions": excluded}
    data["blockers"] = preflight(data, sections)
    if reserve > BUDGET_USD:
        data["blockers"].append("Расчётный резерв превышает бюджет 5,00 USD.")
    return data, suggested


def preflight(data, sections):
    """Check known parts and representative intermediates; enforce exact bounds at dispatch."""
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
    representative = {"summary": "я" * 100, "claims": [{"chunk_id": str(UUID(int=1)),
                      "quote": "я" * 60, "text": "я" * 80} for _ in range(2)]}
    essay = {"step": 9999, "kind": "essay", "genre": data["genre"], "children": [representative],
             "sources": [{"id": str(UUID(int=i + 1)), "text": "я" * 80} for i in range(8)],
             "sample_summaries": ["я" * 100] * 6, "context": context,
             "goal": data["goal"], "style": data["style"], "pages": data["pages"]}
    if data.get("chapter_range"):
        essay.pop("children")
        # Check the mandatory root evidence. Optional samples are packed at dispatch.
        essay.update(book_summary="я" * 280,
                     root_claims=[{"chunk_id": str(UUID(int=i + 1)), "text": "я" * 140} for i in range(2)],
                     sources=[{"id": str(UUID(int=i + 1)), "text": "я" * 100} for i in range(2)],
                     sample_summaries=[])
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
        available = False
        if db.settings.public_demo_enabled:
            try:
                live_approval(db.settings, {"digest": stamp, "snapshot": data, "public_consent_at": True})
                available = True
            except Problem:
                pass
        return {"id": plan, "digest": stamp, "snapshot": data, "suggested": suggested,
                "external_enabled": available, "live_available": available,
                "public_demo": db.settings.public_demo_enabled, "state": "prepared"}


def reuse_source(conn, owner, book, source_id, seen=None):
    """Only a complete, verified analysis from a failed final step may be reused."""
    source = plan_row(conn, owner, source_id)
    data = source["snapshot"]
    version = data["version"]
    seen = set() if seen is None else seen
    if str(source_id) in seen or len(seen) >= 8:
        raise Problem("privacy_stale")
    seen.add(str(source_id))
    if (source["book_id"] != book or source["state"] != "failed" or not source["run_id"]
            or version not in ("full-reading-4", "full-reading-5", "full-reading-6", "full-reading-7", "full-reading-8", "full-reading-9")
            or digest(data) != source["digest"] or data["steps"] != graph(data["parts"])):
        raise Problem("privacy_stale")
    if source["reuse_plan_id"]:
        # A reused analysis must retain its verified chain to the original analysis.
        if str(source["reuse_plan_id"]) != data.get("reuse", {}).get("plan_id"):
            raise Problem("privacy_stale")
        parent, _, _, parent_reuse = reuse_source(conn, owner, book, source["reuse_plan_id"], seen)
        if (parent_reuse != data["reuse"] or parent["snapshot"]["parts"] != data["parts"]
                or parent["snapshot"]["steps"] != data["steps"]
                or parent["snapshot"].get("chapter_range") != data.get("chapter_range")):
            raise Problem("privacy_stale")
    elif data.get("reuse"):
        raise Problem("privacy_stale")
    if source["execution"] == "live":
        usage = conn.execute("""SELECT count(*) AS n,bool_and(status='succeeded') AS ok
            FROM ai_usage WHERE scope_digest=%s AND scope_book_id=%s AND scope_step=%s
            AND status<>'cancelled'""", (source["digest"], book, len(data["steps"]) - 1)).fetchone()
        if usage["n"] != 1 or not usage["ok"]:
            raise Problem("privacy_stale")
    steps = conn.execute("""SELECT position,state,result FROM full_reading_steps
        WHERE owner_id=%s AND plan_id=%s ORDER BY position""", (owner, source_id)).fetchall()
    if (len(steps) != len(data["steps"]) or not steps or data["steps"][-1]["kind"] != "essay"
            or any(s["position"] != i for i, s in enumerate(steps))
            or any(s["state"] != "done" or not s["result"] for s in steps[:-1])
            or steps[-1]["state"] != "pending"
            or (steps[-1]["result"] or {}).get("validation_error") not in
               {"legacy_rejected", "source_id", "quote", "provenance", "portrait_link", "portrait_version",
                "paragraph", "length", "quote_limit", "source_required", "personal_note", "schema"}):
        raise Problem("privacy_stale")
    chunks = work.chunk_rows(conn, work.run_row(conn, owner, book, source["run_id"]))
    if len(chunks) != len(data["parts"]):
        raise Problem("privacy_stale")
    for i, (chunk, part) in enumerate(zip(chunks, data["parts"])):
        if (chunk["position"] != i or str(chunk["section_id"]) != part["section"]
                or chunk["start_char"] != part["start"] or chunk["end_char"] != part["end"]
                or hashlib.sha256(chunk["content"].encode()).hexdigest() != part["sha256"]):
            raise Problem("privacy_stale")
    for i, spec in enumerate(data["steps"][:-1]):
        inp = step_input(i, spec, steps, chunks, data)
        validate_brief(steps[i]["result"], spec["kind"], inp, chunks)
    fingerprint = digest({"steps": steps, "chunks": [str(c["id"]) for c in chunks]})
    return source, steps, chunks, {"plan_id": str(source_id), "digest": source["digest"],
                                 "results_hash": fingerprint, "steps": len(steps) - 1}


def prepare_final(db, owner, book, source_id, pages=None):
    from . import ai_usage
    from .full_reading_transport import request
    with db.connect() as conn:
        lock_owner(conn, owner)
        source, steps, chunks, reuse = reuse_source(conn, owner, book, source_id)
        data = dict(source["snapshot"])
        data.pop("plan_id", None)
        if pages is not None:
            data["pages"] = pages
        price_version, cap, rates = load_price(MODEL, "responses")
        if cap < INPUT:
            raise Problem("ai_policy")
        inp = step_input(len(steps) - 1, data["steps"][-1], steps, chunks, data)
        if len(ai_usage.canonical("full_reading", MODEL, request("essay", inp), OUTPUT["essay"])) + 4096 > INPUT:
            raise Problem("ai_budget")
        plan = uuid4()
        data.update(version=VERSION, plan_id=str(plan), model=MODEL, input_limit=INPUT, output_limits=OUTPUT,
                    price_version=price_version, price_fingerprint=digest({k: str(v) for k, v in rates.items()}),
                    reserve_usd=str(cost(INPUT, OUTPUT["essay"], 0, rates)), budget_usd=str(BUDGET_USD), reuse=reuse,
                    planned_requests=1, reused_steps=len(steps) - 1, blockers=[],
                    categories=["сохранённые промежуточные выводы и цитаты", "выбранные высказывания", "цель чтения"])
        stamp = digest(data)
        conn.execute("""INSERT INTO full_reading_plans(id,owner_id,book_id,digest,snapshot,expires_at,state,reuse_plan_id)
            VALUES (%s,%s,%s,%s,%s,clock_timestamp()+interval '30 minutes','prepared',%s)""",
            (plan, owner, book, stamp, Jsonb(data), source_id))
        for item in data["context"]:
            conn.execute("INSERT INTO full_reading_items VALUES (%s,%s,%s)", (owner, plan, UUID(item["id"])))
        for section in dict.fromkeys(p["section"] for p in data["parts"]):
            conn.execute("INSERT INTO full_reading_sections VALUES (%s,%s,%s,%s)", (owner, plan, book, UUID(section)))
        row = plan_row(conn, owner, plan)
        validate(conn, row)
        return {"id": plan, "digest": stamp, "snapshot": data, "external_enabled": False, "state": "prepared"}


def remap_chunks(value, mapping):
    if isinstance(value, list):
        return [remap_chunks(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: mapping.get(v, v) if k == "chunk_id" and isinstance(v, str) else remap_chunks(v, mapping)
                for k, v in value.items()}
    return value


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
            or data["output_limits"] != OUTPUT or data.get("budget_usd") != str(BUDGET_USD)):
        raise Problem("privacy_stale")
    price_version, _, rates = load_price(MODEL, "responses")
    if price_version != data["price_version"] or digest({k: str(v) for k, v in rates.items()}) != data["price_fingerprint"]:
        raise Problem("privacy_stale")
    scope = data.get("chapter_range")
    book, sections, parts = source_plan(conn, row["owner_id"], row["book_id"], scope)
    if scope and (not sections or str(sections[0]["id"]) != scope["start_id"]
                  or str(sections[-1]["id"]) != scope["end_id"]
                  or sections[0]["position"] != scope["start_position"] or sections[-1]["position"] != scope["end_position"]
                  or sections[0]["heading"] != scope["start_heading"] or sections[-1]["heading"] != scope["end_heading"]):
        raise Problem("privacy_stale")
    if (book["version"] != data["book_version"] or book["sha256"] != data["book_sha256"]
            or work.text_hash(sections) != data["text_hash"] or parts != data["parts"]):
        raise Problem("privacy_stale")
    if data.get("reuse"):
        if str(row["reuse_plan_id"]) != data["reuse"]["plan_id"]:
            raise Problem("privacy_stale")
        source, _, _, reuse = reuse_source(conn, row["owner_id"], row["book_id"], row["reuse_plan_id"])
        if (reuse != data["reuse"] or source["snapshot"]["steps"] != data["steps"]
                or source["snapshot"]["parts"] != data["parts"] or data["planned_requests"] != 1):
            raise Problem("privacy_stale")
    elif row["reuse_plan_id"] is not None:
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
        progress = conn.execute("""SELECT position,state,result->>'validation_error' AS validation_error FROM full_reading_steps
            WHERE owner_id=%s AND plan_id=%s ORDER BY position""", (owner, plan)).fetchall()
        failure = conn.execute("SELECT error_code FROM reading_essays WHERE owner_id=%s AND id=%s",
                               (owner, row["essay_id"])).fetchone() if row["essay_id"] else None
        usage = conn.execute("""SELECT count(*) AS requests,coalesce(sum(input_tokens),0) AS input_tokens,
            coalesce(sum(output_tokens),0) AS output_tokens,coalesce(sum(estimated_usage_usd),0) AS estimated_usd,
            coalesce(sum(accounted_usd),0) AS accounted_usd FROM ai_usage
            WHERE scope_book_id=%s AND scope_digest=%s AND status<>'cancelled'""",
            (row["book_id"], row["digest"])).fetchone()
        try:
            live_approval(db.settings, row | ({"public_consent_at": True}
                          if db.settings.public_demo_enabled and row["state"] == "prepared" else {}))
            live_available = True
        except Problem:
            live_available = False
        return {k: row[k] for k in ("id", "digest", "state", "essay_id", "expires_at")} | {
            "snapshot": row["snapshot"], "live_available": live_available,
            "public_demo": db.settings.public_demo_enabled, "progress": progress,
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
    if not settings.ai_external_enabled:
        raise Problem("ai_policy")
    if settings.public_demo_enabled:
        policy, _ = load_policy(settings, row["digest"])
        if (not row.get("public_consent_at") or row["snapshot"]["model"] != MODEL
                or Decimal(row["snapshot"]["reserve_usd"]) > policy.budget_usd):
            raise Problem("ai_policy")
        return policy
    try:
        inline = settings.full_reading_approval_json.get_secret_value().strip()
        if inline and settings.full_reading_approval_file:
            raise ValueError()
        raw = inline.encode("utf-8") if inline else settings.full_reading_approval_file.read_bytes()
        if len(raw) > 16384:
            raise ValueError()
        approval = Approval.model_validate_json(raw)
        if (approval.plan_digest != row["digest"] or approval.owner != row["owner_id"]
                or approval.model != row["snapshot"]["model"] or approval.expires_at.tzinfo is None
                or approval.expires_at <= datetime.now(timezone.utc)
                or approval.budget_usd > BUDGET_USD
                or approval.budget_usd < Decimal(row["snapshot"]["reserve_usd"])):
            raise ValueError()
        policy, _ = load_policy(settings)
        if (not policy.pilot_id.startswith("full-reading-") or policy.budget_usd > approval.budget_usd
                or policy.budget_usd < Decimal(row["snapshot"]["reserve_usd"])):
            raise ValueError()
        if policy.max_requests < row["snapshot"].get("planned_requests", len(row["snapshot"]["steps"])):
            raise ValueError()
        if not any(p.operation == "full_reading" and p.model == MODEL and row["digest"] in p.payload_hashes
                   and p.max_input_tokens >= INPUT and p.max_output_tokens >= max(OUTPUT.values())
                   and p.max_cost_usd >= max(cost(INPUT, n, 0, load_price(MODEL, "responses")[2])
                                              for n in OUTPUT.values()) for p in policy.permissions):
            raise ValueError()
        return approval
    except (OSError, ValueError, AttributeError):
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
            if db.settings.public_demo_enabled:
                if not fields.demo_consent:
                    raise Problem("ai_policy")
                conn.execute("UPDATE full_reading_plans SET public_consent_at=clock_timestamp() WHERE id=%s", (plan,))
                row = row | {"public_consent_at": True}
            live_approval(db.settings, row)
        data = row["snapshot"]
        jobs.job_capacity(conn, db, owner)
        consume_request(conn, owner, "jobs", db.settings.jobs_requests_per_minute)
        if conn.execute("SELECT 1 FROM reading_essays WHERE owner_id=%s AND request_key=%s",
                        (owner, fields.request_key)).fetchone():
            raise Problem("request_key_conflict")
        reused_steps, reused_chunks = [], []
        if row["reuse_plan_id"]:
            _, reused_steps, reused_chunks, _ = reuse_source(conn, owner, row["book_id"], row["reuse_plan_id"])
        run, essay = uuid4(), uuid4()
        mapping = {str(c["id"]): str(uuid5(run, str(i))) for i, c in enumerate(reused_chunks)}
        version = conn.execute("SELECT coalesce(max(version),0)+1 AS n FROM work_runs WHERE owner_id=%s AND book_id=%s",
                               (owner, row["book_id"])).fetchone()["n"]
        config = {"provider": "fixture", "genre": data["genre"], "chunk_size": CHARS, "overlap": 0,
                  "chapter_range": data.get("chapter_range"),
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
            if reused_chunks:
                old = reused_chunks[i]
                conn.execute("UPDATE work_chunks SET embedding=%s,analysis=%s WHERE owner_id=%s AND id=%s",
                             (old["embedding"],
                              Jsonb(remap_chunks(old["analysis"], mapping)) if old["analysis"] is not None else None,
                              owner, uuid5(run, str(i))))
                if work.vector_column(conn):
                    conn.execute("""UPDATE work_chunks target SET embedding_vector=source.embedding_vector
                        FROM work_chunks source WHERE target.owner_id=%s AND target.id=%s
                        AND source.owner_id=%s AND source.id=%s""", (owner, uuid5(run, str(i)), owner, old["id"]))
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
            copied = bool(reused_steps and i < len(reused_steps) - 1)
            conn.execute("INSERT INTO full_reading_steps(owner_id,plan_id,position,state,result) VALUES (%s,%s,%s,%s,%s)",
                         (owner, plan, i, "done" if copied else "pending",
                          Jsonb(remap_chunks(reused_steps[i]["result"], mapping)) if copied else None))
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


def quote_options(text):
    """Offer exact, bounded excerpts so the model need not reproduce quotations."""
    options = []
    for match in re.finditer(r"\S[^\r\n\x00-\x1f]*?(?:[.!?…]+(?=\s|$)|(?=[\r\n\x00-\x1f]|$))", text):
        candidate = match.group().strip()
        while candidate and (len(candidate) > 100 or len(candidate.encode("utf-8")) > 200):
            candidate = candidate.rsplit(maxsplit=1)[0] if " " in candidate else ""
        if candidate and candidate not in options:
            options.append(candidate)
    if len(options) > 6:
        return [options[round(i * (len(options) - 1) / 5)] for i in range(6)]
    return options


def step_input(index, step, steps, chunks, data):
    base = {"step": index, "kind": step["kind"], "genre": data["genre"]}
    if step["kind"] == "part":
        chunk = chunks[step["part"]]
        return base | {"quote_options": quote_options(chunk["content"]),
                       "source": {"id": str(chunk["id"]), "text": chunk["content"],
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
    by_id = {str(c["id"]): c for c in chunks}
    # Include the root's evidence as well as a bounded sample of the original parts.
    claims = [c for child in children for c in child["claims"]] + [s["claims"][0] for s in samples]
    sources, seen = [], set()
    for claim in claims:
        source_id, quote = claim["chunk_id"], claim["quote"]
        if source_id not in by_id or not quote or quote not in by_id[source_id]["content"]:
            raise InvalidReadingOutput("source_id")
        if source_id not in seen:
            sources.append({"id": source_id, "text": quote})
            seen.add(source_id)
    context = [{k: item[k] for k in ("id", "version", "text", "kind", "origin", "confirmation")}
               for item in data["context"]]
    def summary_excerpt(text, limit):
        if len(text) <= limit:
            return text
        return text[:limit + 1].rsplit(" ", 1)[0].rstrip()
    root = children[0]
    if data.get("chapter_range"):
        from . import ai_usage
        from .full_reading_transport import request
        root_ids = {c["chunk_id"] for c in root["claims"]}
        result = base | {"book_summary": root["summary"],
                         "root_claims": [{"chunk_id": c["chunk_id"], "text": c["text"]} for c in root["claims"]],
                         "sources": sources, "sample_summaries": [s["summary"] for s in samples],
                         "context": context, "goal": data["goal"], "style": data["style"], "pages": data["pages"]}
        def fits():
            return len(ai_usage.canonical("full_reading", MODEL, request("essay", result), OUTPUT["essay"])) + 4096 <= INPUT
        # Preserve complete quotes, root claims and portrait items. Drop optional samples as needed.
        while result["sample_summaries"] and not fits():
            result["sample_summaries"].pop()
        while not fits():
            optional = next((i for i in range(len(sources) - 1, -1, -1) if sources[i]["id"] not in root_ids), None)
            if optional is None:
                raise Problem("ai_budget")
            sources.pop(optional)
        return result
    return base | {"book_summary": summary_excerpt(root["summary"], 160),
                   "root_claims": [{"chunk_id": c["chunk_id"], "text": c["text"]} for c in root["claims"]],
                   "sources": sources, "sample_summaries": [summary_excerpt(s["summary"], 80) for s in samples], "context": context,
                   "goal": data["goal"], "style": data["style"], "pages": data["pages"]}


def validate_essay_sources(draft, inp):
    allowed = {s["id"]: s["text"] for s in inp["sources"]}
    if any(str(source) not in allowed for p in draft.paragraphs for source in p.sources):
        raise InvalidReadingOutput("source_id")
    for note in draft.notes:
        source = allowed.get(str(note.chunk_id)) if note.chunk_id else None
        if note.chunk_id and source is None:
            raise InvalidReadingOutput("source_id")
        if note.quote and (source is None or note.quote not in source):
            raise InvalidReadingOutput("quote")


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
    response_received = False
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
                response_received = False

            def check():
                with db.connect() as conn:
                    _, fresh = current(conn)
                    if not fresh or fresh["id"] != plan_id or fresh["digest"] != stamp:
                        raise Problem("ai_policy")
                    live_approval(db.settings, fresh)

            adapter = transport or (OpenAITransport(db.settings) if live else FixtureTransport())
            output = adapter.call(spec["kind"], payload, plan_digest=stamp, check=check, book_id=row["book_id"])
            response_received = True
            if spec["kind"] != "essay":
                brief = validate_brief(output, spec["kind"], inp, chunks)
                output = brief.model_dump(mode="json")
            else:
                try:
                    draft = EssayDraft.model_validate(output)
                except ValidationError:
                    raise InvalidReadingOutput("schema") from None
                validate_essay_sources(draft, inp)
                if data["context"] and not any(n.kind == "personal" for n in draft.notes):
                    raise InvalidReadingOutput("personal_note")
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
                invalid = isinstance(error, (InvalidReadingOutput, SourceValidationError))
                usage = conn.execute("""SELECT status FROM ai_usage WHERE scope_digest=%s AND scope_book_id=%s
                    AND scope_step=%s AND status<>'cancelled'""",
                    (row["digest"], row["book_id"], active_position)).fetchall() if live and active_position is not None else []
                uncertain = live and not invalid and (
                    any(u["status"] in ("reserved", "unknown") for u in usage)
                    or (not response_received and not usage and isinstance(error, Problem)
                        and error.code == "ai_usage_unknown"))
                if uncertain:
                    conn.execute("""UPDATE full_reading_steps SET state='unknown',updated_at=clock_timestamp()
                        WHERE owner_id=%s AND plan_id=%s AND state='sending'""", (owner, row["id"]))
                if active_position is not None:
                    conn.execute("""UPDATE full_reading_steps SET state=%s,updated_at=clock_timestamp()
                        WHERE owner_id=%s AND plan_id=%s AND position=%s AND state='sending'""",
                        ("unknown" if uncertain else "pending", owner, row["id"], active_position))
                    if invalid or response_received:
                        reason = error.details["validation_reason"] if invalid else "processing"
                        conn.execute("""UPDATE full_reading_steps SET result=%s,updated_at=clock_timestamp()
                            WHERE owner_id=%s AND plan_id=%s AND position=%s""",
                            (Jsonb({"validation_error": reason}),
                             owner, row["id"], active_position))
                conn.execute("UPDATE full_reading_plans SET state=%s WHERE id=%s",
                             ("unknown" if uncertain else "failed", row["id"]))
                conn.execute("""UPDATE work_runs SET status='failed',error_code=%s,updated_at=clock_timestamp()
                    WHERE owner_id=%s AND id=%s""", ("ai_usage_unknown" if uncertain else
                        error.code if isinstance(error, Problem) else "reading_invalid", owner, row["run_id"]))
        if isinstance(error, Problem):
            raise
        raise Problem("reading_invalid") from None
