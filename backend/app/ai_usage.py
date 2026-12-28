"""Fail-closed authorization and durable accounting for text-only OpenAI calls."""

import hashlib
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .config import Settings
from .db import Database
from .errors import Problem

Operation = Literal["technical", "interview", "work_analysis", "embedding", "reading", "reading_pilot", "full_reading"]
QUANTUM = Decimal("0.000000000001")
MILLION = Decimal(1_000_000)
PRICES = Path(__file__).with_name("ai_prices.json")
automatic_recovery = ContextVar("automatic_recovery", default=False)
_reading_pilot = ContextVar("reading_pilot", default=None)
_full_reading = ContextVar("full_reading", default=None)


@contextmanager
def full_reading_scope(plan_digest, check, book_id=None, step=None):
    token = _full_reading.set((plan_digest, check, book_id, step))
    try:
        yield
    finally:
        _full_reading.reset(token)


@contextmanager
def reading_pilot_scope(digest, check_approval):
    """Local CLI only. Bind one request to its approval and recheck before sending."""
    token = _reading_pilot.set((digest, check_approval))
    try:
        yield
    finally:
        _reading_pilot.reset(token)

# SDK debug logs can contain request options and HTTP headers.
for logger_name in ("openai", "httpx", "httpcore"):
    logging.getLogger(logger_name).setLevel(logging.CRITICAL + 1)


@contextmanager
def recovery_scope(reclaimed):
    token = automatic_recovery.set(reclaimed)
    try:
        yield
    finally:
        automatic_recovery.reset(token)


class StrictPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Permission(StrictPolicy):
    operation: Operation
    model: str = Field(min_length=1, max_length=100)
    max_input_tokens: int = Field(ge=1, le=16000)
    max_output_tokens: int = Field(ge=0, le=50000)
    max_cost_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=12)
    payload_hashes: list[str] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def hashes_are_digests(self):
        if any(len(h) != 64 or any(c not in "0123456789abcdef" for c in h) for h in self.payload_hashes):
            raise ValueError("Invalid digest")
        return self


class Policy(StrictPolicy):
    version: str = Field(min_length=1, max_length=80)
    pilot_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    enabled: bool = False
    expires_at: AwareDatetime
    budget_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=12)
    max_requests: int = Field(ge=1, le=10000)
    permissions: list[Permission] = Field(max_length=100)


def canonical(operation, model, payload, max_output):
    return json.dumps({"operation": operation, "model": model, "payload": payload,
                       "max_output_tokens": max_output}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def payload_digest(operation, model, payload, max_output):
    return hashlib.sha256(canonical(operation, model, payload, max_output)).hexdigest()


def load_policy(settings, plan_digest=None):
    if not settings.ai_external_enabled:
        raise Problem("ai_policy")
    if settings.access_mode == "cloud" and settings.public_demo_enabled:
        now = datetime.now(timezone.utc)
        if (not settings.public_demo_active() or not settings.cloud_ai_starts_at
                or not settings.cloud_ai_expires_at or not settings.cloud_ai_starts_at <= now < settings.cloud_ai_expires_at
                or not plan_digest or len(plan_digest) != 64
                or any(c not in "0123456789abcdef" for c in plan_digest)):
            raise Problem("ai_policy")
        policy = Policy(version="public-demo-1", pilot_id="full-reading-cloud", enabled=True,
                        expires_at=settings.cloud_ai_expires_at, budget_usd=Decimal("5"), max_requests=10000,
                        permissions=[Permission(operation="full_reading", model="gpt-6-luna", max_input_tokens=16000,
                                                max_output_tokens=50000, max_cost_usd=Decimal("1"),
                                                payload_hashes=[plan_digest])])
        return policy, hashlib.sha256(policy.model_dump_json().encode()).digest()
    try:
        inline = settings.ai_policy_json.get_secret_value().strip()
        if inline and settings.ai_policy_file:
            raise ValueError()
        raw = inline.encode("utf-8") if inline else settings.ai_policy_file.read_bytes()
        if len(raw) > 1024 * 1024:
            raise ValueError()
        policy = Policy.model_validate_json(raw)
        now = datetime.now(timezone.utc)
        if not policy.enabled or policy.expires_at <= now:
            raise ValueError()
        if settings.access_mode == "cloud":
            if (not settings.cloud_ai_starts_at or not settings.cloud_ai_expires_at
                    or not settings.cloud_ai_starts_at <= now < settings.cloud_ai_expires_at
                    or (settings.public_demo_enabled and (not settings.public_demo_active()
                        or policy.expires_at > settings.public_demo_expires_at))
                    or policy.expires_at > settings.cloud_ai_expires_at
                    or policy.pilot_id != "full-reading-cloud"
                    or policy.budget_usd > Decimal("5")
                    or not policy.permissions
                    or any(p.operation != "full_reading" or p.model != "gpt-6-luna"
                           for p in policy.permissions)):
                raise ValueError()
        return policy, hashlib.sha256(raw).digest()
    except (OSError, ValueError, AttributeError):
        raise Problem("ai_policy") from None


def load_price(model, kind):
    try:
        catalog = json.loads(PRICES.read_text(encoding="utf-8"))
        row = catalog["models"][model]
        if catalog["currency"] != "USD" or catalog["unit_tokens"] != 1_000_000 or row["kind"] != kind:
            raise ValueError()
        rates = {k: Decimal(row[k]) for k in ("input", "cached_input", "input_upper", "output")}
        if (any(not v.is_finite() or v < 0 for v in rates.values())
                or rates["input_upper"] < max(rates["input"], rates["cached_input"])
                or not 1 <= row["max_input_tokens"] <= 16000):
            raise ValueError()
        return catalog["version"], row["max_input_tokens"], rates
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        raise Problem("ai_policy") from None


def cost(input_tokens, output_tokens, cached_tokens, rates):
    return ((Decimal(input_tokens - cached_tokens) * rates["input_upper"]
             + Decimal(cached_tokens) * rates["cached_input"]
             + Decimal(output_tokens) * rates["output"]) / MILLION).quantize(QUANTUM, rounding=ROUND_CEILING)


def authorize(settings, operation, model, payload, max_output):
    if automatic_recovery.get():
        raise Problem("ai_retry")
    if not settings.openai_api_key.get_secret_value().strip() or operation == "reading":
        raise Problem("ai_policy")
    scope = _full_reading.get() if operation == "full_reading" else None
    policy, stamp = load_policy(settings, scope[0] if scope else None)
    kind = "embedding" if operation == "embedding" else "responses"
    version, price_cap, rates = load_price(model, kind)
    encoded = canonical(operation, model, payload, max_output)
    digest = hashlib.sha256(encoded).hexdigest()
    if operation == "reading_pilot":
        scope = _reading_pilot.get()
        if not scope or scope[0] != digest or not policy.pilot_id.startswith(("reading-12-2-", "reading-12-4-")):
            raise Problem("ai_policy")
    if operation == "full_reading" and (not scope or not scope[2] or scope[3] is None
                                        or not policy.pilot_id.startswith("full-reading-")):
        raise Problem("ai_policy")
    permission_digest = scope[0] if scope else digest
    # Text-only requests, no tools or files. UTF-8 bytes plus framing headroom
    # deliberately overestimates ordinary tokenization. Reject oversized input.
    input_bound = len(encoded) + 4096
    permission = next((p for p in policy.permissions if p.operation == operation and p.model == model
                       and permission_digest in p.payload_hashes), None)
    if (permission is None or input_bound > min(permission.max_input_tokens, price_cap)
            or max_output < 0 or max_output > permission.max_output_tokens
            or (kind == "embedding" and max_output != 0)):
        raise Problem("ai_policy")
    reserve = cost(input_bound, max_output, 0, rates)
    if reserve > permission.max_cost_usd:
        raise Problem("ai_budget")
    return policy, stamp, version, rates, digest, input_bound, reserve


def metered_call(settings, operation, model, payload, max_output, send, usage, *, pilot_once=False,
                 pilot_constraints=None):
    """send is called once at most. usage returns model, input, output, cached."""
    policy, stamp, version, rates, digest, bound, reserve = authorize(
        settings, operation, model, payload, max_output)
    if policy.pilot_id.startswith(("quality-11-2-", "reading-12-2-", "reading-12-4-")) and not pilot_once:
        raise Problem("ai_policy")
    if operation == "reading_pilot" and (not pilot_once or not _reading_pilot.get()):
        raise Problem("ai_policy")
    if pilot_once and (not pilot_constraints or policy != pilot_constraints["policy"]
                       or version != pilot_constraints["price_version"] or rates != pilot_constraints["rates"]):
        raise Problem("ai_policy")
    db = Database(settings)
    entry = uuid4()
    with db.connect() as conn:
        # One lock for all pilots also prevents races during manual reconciliation.
        conn.execute("SELECT pg_advisory_xact_lock(11011101)")
        totals = conn.execute("""SELECT count(*) AS n, coalesce(sum(accounted_usd), 0) AS spent,
            coalesce(bool_or(accounted_usd > reserved_usd), false) AS overrun,
            coalesce(bool_or(status IN ('reserved','unknown')), false) AS unresolved
            FROM ai_usage WHERE pilot_id = %s AND status <> 'cancelled'""", (policy.pilot_id,)).fetchone()
        if totals["overrun"] or totals["n"] >= policy.max_requests or totals["spent"] + reserve > policy.budget_usd:
            raise Problem("ai_budget")
        if (pilot_once or operation == "full_reading") and totals["unresolved"]:
            raise Problem("ai_usage_unknown")
        previous = conn.execute("""SELECT id, retry_authorized FROM ai_usage WHERE pilot_id = %s
            AND payload_hash = %s AND status <> 'cancelled' ORDER BY created_at DESC, id DESC LIMIT 1""",
            (policy.pilot_id, digest)).fetchone()
        if previous:
            if pilot_once or operation == "full_reading" or not previous["retry_authorized"]:
                raise Problem("ai_retry")
            conn.execute("UPDATE ai_usage SET retry_authorized = false, updated_at = now() WHERE id = %s",
                         (previous["id"],))
        scope = _full_reading.get() if operation == "full_reading" else None
        conn.execute("""INSERT INTO ai_usage (id, pilot_id, operation, model, policy_version, price_version,
            payload_hash, status, reserved_usd, accounted_usd,scope_digest,scope_book_id,scope_step)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'reserved',%s,%s,%s,%s,%s)""",
            (entry, policy.pilot_id, operation, model, policy.version, version, digest, reserve, reserve,
             scope[0] if scope else None, scope[2] if scope else None, scope[3] if scope else None))

    # A changed or disabled policy must not authorize an already reserved call.
    try:
        _, current_stamp = load_policy(settings, scope[0] if scope else None)
        if current_stamp != stamp:
            raise Problem("ai_policy")
        if pilot_once:
            current_version, _, current_rates = load_price(model, "responses")
            if current_version != version or current_rates != rates:
                raise Problem("ai_policy")
        if operation == "reading_pilot":
            _reading_pilot.get()[1]()
        if operation == "full_reading":
            _full_reading.get()[1]()
    except Problem:
        with db.connect() as conn:
            conn.execute("UPDATE ai_usage SET status='cancelled', accounted_usd=0, updated_at=now() WHERE id=%s", (entry,))
        raise

    try:
        result = send()
        actual_model, incoming, outgoing, cached = usage(result)
        cached = 0 if cached is None else cached
        if (actual_model != model or any(type(n) is not int or n < 0 for n in (incoming, outgoing, cached))
                or cached > incoming):
            raise Problem("ai_usage_unknown")
        actual = cost(incoming, outgoing, cached, rates)
        estimated_usage = cost(incoming, outgoing, cached, rates | {"input_upper": rates["input"]})
        valid = incoming <= bound and outgoing <= max_output
        # An observed overrun blocks further calls even if its calculated cost is small.
        if not valid:
            actual = max(actual, reserve + QUANTUM)
        with db.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(11011101)")
            conn.execute("""UPDATE ai_usage SET status=%s, accounted_usd=%s, input_tokens=%s,
                output_tokens=%s, cached_tokens=%s, estimated_usage_usd=%s, updated_at=now() WHERE id=%s""",
                ("succeeded" if valid else "unknown", actual, incoming, outgoing, cached, estimated_usage, entry))
        if not valid:
            raise Problem("ai_usage_unknown")
        return result
    except Exception:
        # A timeout, process loss or malformed response may still be billable.
        with db.connect() as conn:
            conn.execute("UPDATE ai_usage SET status='unknown', updated_at=now() WHERE id=%s AND status='reserved'", (entry,))
        raise


def approve_retry(db, entry):
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(11011101)")
        row = conn.execute("""UPDATE ai_usage SET retry_authorized=true, updated_at=now()
            WHERE id=%s AND (status IN ('unknown','succeeded')
                OR (status='reserved' AND created_at < now() - interval '5 minutes'))
            RETURNING id""", (entry,)).fetchone()
        if not row:
            raise Problem("ai_retry")


def reconcile(db, entry, incoming, outgoing, cached):
    """Record operator-verified usage; keep the original price version authoritative."""
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(11011101)")
        row = conn.execute("""SELECT *, created_at < now() - interval '5 minutes' AS stale
                              FROM ai_usage WHERE id=%s FOR UPDATE""", (entry,)).fetchone()
        if (not row or not (row["status"] == "unknown" or (row["status"] == "reserved" and row["stale"]))
                or not 0 <= cached <= incoming or outgoing < 0):
            raise Problem("ai_usage_unknown")
        version, _, rates = load_price(row["model"], "embedding" if row["operation"] == "embedding" else "responses")
        if version != row["price_version"] or (row["operation"] == "embedding" and outgoing):
            raise Problem("ai_policy")
        amount = cost(incoming, outgoing, cached, rates)
        conn.execute("""UPDATE ai_usage SET status='succeeded', accounted_usd=%s, input_tokens=%s,
            output_tokens=%s, cached_tokens=%s, updated_at=now() WHERE id=%s""",
            (amount, incoming, outgoing, cached, entry))
