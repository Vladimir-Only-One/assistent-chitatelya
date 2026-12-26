"""One-shot 12.4 corrected essay pilot. Preparation never contacts a provider."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from . import ai_usage, essay_pilot as essay
from .essay_quality import Rating
from .config import Settings
from .db import Database
from .errors import Problem
from .llm import OpenAIResponses
from .local_operations import private_directory, runtime_config
from .quality_pilot import json_bytes, write_json
from .quality_comparison import local_directory

MODEL = essay.MODEL
PILOT_ID = "reading-12-4-v1"
MAX_OUTPUT = 2048
EXPIRES = "2027-01-02T00:00:00Z"
BUDGET = Decimal("1.00")


def pilot_directory(path, *, new=False):
    """Require a local, non-linked directory outside the repository."""
    path = Path(path)
    try:
        if new:
            if not path.is_absolute() or path.name in ("", ".", ".."):
                raise Problem("ai_policy")
            parent = local_directory(path.parent)
            return essay.outside_repository(parent / path.name)
        return essay.outside_repository(local_directory(path))
    except Problem:
        raise Problem("ai_policy") from None


def prepare():
    version, cap, rates = ai_usage.load_price(MODEL, "responses")
    catalog = json.loads(ai_usage.PRICES.read_text(encoding="utf-8"))
    payload = essay.payload_for([essay.CONTEXT])
    encoded = ai_usage.canonical("reading_pilot", MODEL, payload, MAX_OUTPUT)
    digest = hashlib.sha256(encoded).hexdigest()
    bound = len(encoded) + 4096
    reserve = ai_usage.cost(bound, MAX_OUTPUT, 0, rates)
    if bound > cap or reserve > BUDGET:
        raise Problem("ai_budget")
    policy = {"version": PILOT_ID, "pilot_id": PILOT_ID, "enabled": False, "expires_at": EXPIRES,
              "budget_usd": str(BUDGET), "max_requests": 1, "permissions": [{
                  "operation": "reading_pilot", "model": MODEL, "max_input_tokens": cap,
                  "max_output_tokens": MAX_OUTPUT, "max_cost_usd": str(BUDGET), "payload_hashes": [digest]}]}
    manifest = {"pilot_id": PILOT_ID, "model": MODEL, "operation": "reading_pilot", "mode": "moderate",
                "max_output_tokens": MAX_OUTPUT, "request_count": 1, "budget_usd": str(BUDGET),
                "expires_at": EXPIRES, "price_version": version, "price_checked_on": catalog["checked_on"],
                "price_source": catalog["models"][MODEL]["source"],
                "rates_usd_per_million": {k: str(v) for k, v in rates.items()}, "policy": policy,
                "request": {"payload": payload, "sha256": digest, "input_bound": bound, "reserve_usd": str(reserve)},
                "expected_facts": essay.FACTS, "evaluation": essay.RUBRIC + (
                    "Проверить chunk_id персональной ремарки, принадлежность абзацу и версию контекста.",
                    "Отдельно оценить полезность и связность по шкале 0–2.")}
    return {"manifest": manifest, "manifest_sha256": hashlib.sha256(json_bytes(manifest)).hexdigest()}


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    manifest_sha256: str
    approved_at: AwareDatetime


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manifest_sha256: str
    answer_sha256: str
    rating: Rating
    differences: str = Field(default="", max_length=3000)
    decision: Literal["accept_research", "revise", "reject"] | None = None


def draft_files(directory):
    directory = pilot_directory(directory, new=True)
    plan = prepare()
    private_directory(directory)
    write_json(directory / "plan.json", plan)
    write_json(directory / "policy.json", plan["manifest"]["policy"])
    write_json(directory / "approval.json", {"approved": False, "manifest_sha256": plan["manifest_sha256"],
                                            "approved_at": None})
    (directory / "INCOMPLETE").unlink()
    return directory


def validate_approval(plan, settings, directory):
    try:
        if (directory / "INCOMPLETE").exists():
            raise ValueError()
        if json.loads((directory / "plan.json").read_text(encoding="utf-8")) != json.loads(json_bytes(plan)):
            raise ValueError()
        approval = Approval.model_validate_json((directory / "approval.json").read_bytes())
    except (OSError, ValueError):
        raise Problem("ai_policy") from None
    now = datetime.now(timezone.utc)
    if (not approval.approved or approval.manifest_sha256 != plan["manifest_sha256"]
            or approval.approved_at > now or now >= datetime.fromisoformat(EXPIRES.replace("Z", "+00:00"))):
        raise Problem("ai_policy")
    policy, _ = ai_usage.load_policy(settings)
    if policy != ai_usage.Policy.model_validate(dict(plan["manifest"]["policy"], enabled=True)):
        raise Problem("ai_policy")
    return policy


def execute(settings, directory, *, confirmed=False, transport_factory=OpenAIResponses):
    if not confirmed:
        raise Problem("ai_policy")
    directory = pilot_directory(directory)
    configured = settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": directory / "policy.json",
        "openai_model": MODEL, "openai_max_output_tokens": MAX_OUTPUT})
    db = Database(configured)
    with db.connect() as guard:
        if not guard.execute("""SELECT pg_try_advisory_xact_lock(11011204, hashtext(current_schema()))
                                AS locked""").fetchone()["locked"]:
            raise Problem("ai_retry")
        try:
            plan = prepare()
            policy = validate_approval(plan, configured, directory)
            if not configured.openai_api_key.get_secret_value().strip():
                raise Problem("ai_policy")
            return execute_locked(configured, directory, plan, policy, db, transport_factory)
        finally:
            essay.disable_policy(directory, PILOT_ID)


def execute_locked(settings, directory, plan, policy, db, transport_factory):
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM ai_usage WHERE pilot_id=%s LIMIT 1", (policy.pilot_id,)).fetchone():
            raise Problem("ai_retry")
    try:
        write_json(directory / "started.json", {"manifest_sha256": plan["manifest_sha256"]})
    except FileExistsError:
        raise Problem("ai_retry") from None
    manifest = plan["manifest"]
    request = manifest["request"]
    constraints = {"policy": policy, "price_version": manifest["price_version"],
                   "rates": {k: Decimal(v) for k, v in manifest["rates_usd_per_million"].items()}}
    state = {"manifest_sha256": plan["manifest_sha256"], "request_sha256": request["sha256"],
             "transport": "openai" if transport_factory is OpenAIResponses else "substitute",
             "request_status": "not_sent", "validation": {"status": "not_checked"}, "status": "stopped"}

    def recheck():
        if prepare() != plan:
            raise Problem("ai_policy")
        validate_approval(plan, settings, directory)

    try:
        recheck()
        payload = request["payload"]
        with ai_usage.reading_pilot_scope(request["sha256"], recheck):
            answer = transport_factory(settings).respond(payload["turns"], payload["instructions"],
                structured_format=payload["format"], operation="reading_pilot", pilot_once=True,
                pilot_constraints=constraints, service_tier="default", reasoning_effort="none")
        with db.connect() as conn:
            row = conn.execute("""SELECT id, status, model, input_tokens, output_tokens, cached_tokens,
                reserved_usd, accounted_usd FROM ai_usage WHERE pilot_id=%s AND payload_hash=%s""",
                (policy.pilot_id, request["sha256"])).fetchone()
        if not row or row["status"] != "succeeded":
            raise Problem("ai_usage_unknown")
        state["request_status"] = row["status"]
        state["usage"] = row
        state["answer_sha256"] = hashlib.sha256(answer.text.encode("utf-8")).hexdigest()
        write_json(directory / "answer.json", {"mode": "moderate", "model": answer.model, "answer": answer.text,
                   "request_sha256": request["sha256"], "usage": row, "manifest_sha256": plan["manifest_sha256"]})
        if answer.error_code:
            raise Problem(answer.error_code)
        try:
            _, stats = essay.validate_draft(answer.text, "moderate")
        except Problem as error:
            state["validation"] = {"status": "failed", "code": error.code}
            raise
        state["validation"] = {"status": "passed", **stats}
        state["status"] = "succeeded"
    except Exception as error:
        state["error_code"] = error.code if isinstance(error, Problem) else "pilot_failed"
        # A failed transport may still have been billed. Preserve the ledger's actual status.
        try:
            with db.connect() as conn:
                row = conn.execute("""SELECT id, status, model, input_tokens, output_tokens, cached_tokens,
                    reserved_usd, accounted_usd FROM ai_usage WHERE pilot_id=%s AND payload_hash=%s""",
                    (policy.pilot_id, request["sha256"])).fetchone()
            if row:
                state["request_status"] = row["status"]
                state["usage"] = row
        except Exception:
            state["ledger_unavailable"] = True
            state["request_status"] = "unknown"
    finally:
        essay.disable_policy(directory, policy.pilot_id)
    write_json(directory / "result.json", state)
    return state


def inspect_result(directory):
    directory = pilot_directory(directory)
    try:
        plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
        manifest = plan["manifest"]
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        answer_path = directory / "answer.json"
        answer = json.loads(answer_path.read_text(encoding="utf-8")) if answer_path.exists() else None
        digest = hashlib.sha256(json_bytes(manifest)).hexdigest()
        request = manifest["request"]
        if (digest != plan["manifest_sha256"] or digest != result["manifest_sha256"]
                or request["sha256"] != result["request_sha256"]
                or request["sha256"] != ai_usage.payload_digest("reading_pilot", manifest["model"],
                                                               request["payload"], manifest["max_output_tokens"])
                or manifest["pilot_id"] != PILOT_ID):
            raise ValueError()
        if answer is not None:
            answer_hash = hashlib.sha256(answer["answer"].encode("utf-8")).hexdigest()
            if (digest != answer["manifest_sha256"] or answer_hash != result["answer_sha256"]
                    or request["sha256"] != answer["request_sha256"] or answer["mode"] != "moderate"):
                raise ValueError()
        elif result.get("answer_sha256") or result["status"] == "succeeded":
            raise ValueError()
        return {"plan": plan, "result": result, "answer": answer, "response_authenticated": False}
    except (OSError, ValueError, KeyError, TypeError):
        raise Problem("essay_import_invalid") from None


def save_review(directory, draft_path, *, replace=False):
    directory = pilot_directory(directory)
    inspected = inspect_result(directory)
    if inspected["answer"] is None:
        raise Problem("essay_import_invalid")
    try:
        review = Review.model_validate_json(draft_path.read_bytes())
    except (OSError, ValueError):
        raise Problem("invalid_request") from None
    if (review.manifest_sha256 != inspected["plan"]["manifest_sha256"]
            or review.answer_sha256 != inspected["result"]["answer_sha256"]
            or any(str(i) not in essay.CHUNK_IDS for i in review.rating.fragments)):
        raise Problem("invalid_request")
    target = directory / "evaluation.json"
    if target.exists() and not replace:
        raise Problem("quality_conflict")
    record = {"origin": inspected["result"]["transport"], "technical_status": inspected["result"]["validation"],
              "request_status": inspected["result"]["request_status"], **review.model_dump(mode="json")}
    if replace:
        temporary = directory / (str(uuid4()) + ".tmp")
        write_json(temporary, record)
        os.replace(temporary, target)
    else:
        try:
            write_json(target, record)
        except FileExistsError:
            raise Problem("quality_conflict") from None
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare")
    for name in ("draft", "run"):
        command = sub.add_parser(name)
        command.add_argument("--directory", type=Path, required=True)
        if name == "run":
            command.add_argument("--confirm", action="store_true", required=True)
    view = sub.add_parser("inspect", help="View a saved local result without network")
    view.add_argument("--directory", type=Path, required=True)
    template = sub.add_parser("review-template", help="Create an unfilled local review draft")
    template.add_argument("--directory", type=Path, required=True)
    review = sub.add_parser("review", help="Save a manual local review")
    review.add_argument("--directory", type=Path, required=True)
    review.add_argument("--file", type=Path, required=True)
    review.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(json.dumps(prepare(), ensure_ascii=False, indent=2))
        elif args.command == "draft":
            draft_files(args.directory)
            print("Черновики созданы. Политика выключена.")
        elif args.command == "inspect":
            print(json.dumps(inspect_result(args.directory), ensure_ascii=False, indent=2))
        elif args.command == "review-template":
            directory = pilot_directory(args.directory)
            inspected = inspect_result(directory)
            if inspected["answer"] is None:
                raise Problem("essay_import_invalid")
            write_json(directory / "evaluation-draft.json", {
                "manifest_sha256": inspected["plan"]["manifest_sha256"],
                "answer_sha256": inspected["result"]["answer_sha256"],
                "rating": Rating().model_dump(mode="json"),
                "differences": "", "decision": None})
            print("Черновик оценки создан.")
        elif args.command == "review":
            save_review(args.directory, args.file, replace=args.replace)
            print("Оценка сохранена локально.")
        else:
            dsn, _, _, _ = runtime_config()
            state = execute(Settings(_env_file=essay.ROOT / ".env", database_url=dsn),
                            args.directory, confirmed=args.confirm)
            print("Пилот завершён." if state["status"] == "succeeded" else "Пилот остановлен. Проверьте локальный результат.")
            if state["status"] != "succeeded":
                raise SystemExit(1)
    except Problem as error:
        parser.exit(1, f"Пилот остановлен: {error.code}\n")
    except Exception:
        parser.exit(1, "Пилот остановлен. Проверьте локальный журнал учёта.\n")


if __name__ == "__main__":
    main()
