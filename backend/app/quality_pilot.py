"""Offline review and explicitly approved, one-shot quality pilot."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict

from . import ai_usage, reading
from .config import Settings
from .db import Database
from .errors import Problem
from .llm import OpenAIResponses

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / ".local" / "ai-quality-pilot"
MODEL = "gpt-6-luna"
MAX_OUTPUT = 512
PILOT_ID = "quality-11-2-v1"
EXPIRES = "2027-01-02T00:00:00Z"
GOAL = "Отделить сообщённые события от предположений о мотивах Льва."
FRAGMENTS = (
    "Вечером смотритель Лев зажёг фонарь у переправы.",
    "Паром задержался из-за густого тумана.",
    "Лев оставил на причале записку с предупреждением и ушёл за верёвкой.",
    "Утром паромщик прочитал записку. О дальнейших событиях рассказ не сообщает.",
)
CONTEXT_TEXT = "читателю интересно, как люди предупреждают друг друга о рисках"
INSTRUCTIONS = (
    "Разбери вымышленный текст на русском языке для указанной цели. "
    "Отдели сообщённые события от предположений о мотивах Льва. "
    "Указывай ID фрагментов F1–F4 для каждого факта и интерпретации. "
    "Цитаты, если нужны, воспроизводи дословно из указанного фрагмента. "
    "Не добавляй событий и не утверждай мотивы как факты. "
    "При пустом context не используй сведения о читателе. "
    "При непустом context используй только выбранный вымышленный контекст как возможный акцент. "
    "Дай краткий связный ответ с обозначением неопределённости."
)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def selected_context():
    # Reuse the reading candidate ranking on a wholly synthetic in-memory row.
    row = {"id": "00000000-0000-4000-8000-000000000112", "version": 1,
           "kind": "belief", "origin": "direct_statement", "confirmation": "confirmed",
           "content": CONTEXT_TEXT, "actuality": "current", "conditions": None}
    run = {"settings": {"genre": "fiction"}, "result": {"themes": ["предупреждения"]}}
    return reading.rank_candidates([row], run, GOAL)[:1]


def request_payload(context):
    material = {
        "settings": {"goal": GOAL, "pages": "1-2"},
        "genre": "fiction",
        "source_words": sum(len(fragment.split()) for fragment in FRAGMENTS),
        "chunks": [{"id": f"F{i}", "content": text} for i, text in enumerate(FRAGMENTS, 1)],
        "context": context,
    }
    return {"turns": [{"role": "user", "content": json_bytes(material).decode("utf-8")}],
            "instructions": INSTRUCTIONS, "format": None, "service_tier": "default"}


def prepare():
    version, cap, rates = ai_usage.load_price(MODEL, "responses")
    catalog = json.loads(ai_usage.PRICES.read_text(encoding="utf-8"))
    requests = []
    context = selected_context()
    if len(context) != 1:
        raise Problem("ai_policy")
    for mode, items in (("neutral", []), ("moderate", context)):
        payload = request_payload(items)
        encoded = ai_usage.canonical("technical", MODEL, payload, MAX_OUTPUT)
        bound = len(encoded) + 4096
        if bound > cap:
            raise Problem("ai_budget")
        reserve = ai_usage.cost(bound, MAX_OUTPUT, 0, rates)
        if reserve > Decimal("0.01"):
            raise Problem("ai_budget")
        requests.append({"mode": mode, "payload": payload, "sha256": hashlib.sha256(encoded).hexdigest(),
                         "input_bound": bound, "reserve_usd": str(reserve)})
    policy = {"version": "quality-11-2-v1", "pilot_id": PILOT_ID, "enabled": False,
              "expires_at": EXPIRES, "budget_usd": "1.00", "max_requests": 2,
              "permissions": [{"operation": "technical", "model": MODEL, "max_input_tokens": cap,
                  "max_output_tokens": MAX_OUTPUT, "max_cost_usd": "0.01",
                  "payload_hashes": [r["sha256"] for r in requests]}]}
    manifest = {"model": MODEL, "operation": "technical", "max_output_tokens": MAX_OUTPUT, "store": False,
                "price_version": version, "price_checked_on": catalog["checked_on"],
                "price_source": catalog["models"][MODEL]["source"],
                "rates_usd_per_million": {k: str(v) for k, v in rates.items()},
                "policy": policy, "requests": requests}
    return {"manifest": manifest, "manifest_sha256": hashlib.sha256(json_bytes(manifest)).hexdigest()}


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    manifest_sha256: str
    approved_at: AwareDatetime


def validate_approval(plan, settings, approval_path):
    try:
        approval = Approval.model_validate_json(approval_path.read_bytes())
    except (OSError, ValueError):
        raise Problem("ai_policy") from None
    now = datetime.now(timezone.utc)
    if (not approval.approved or approval.manifest_sha256 != plan["manifest_sha256"]
            or approval.approved_at > now or now >= datetime.fromisoformat(EXPIRES.replace("Z", "+00:00"))):
        raise Problem("ai_policy")
    policy, _ = ai_usage.load_policy(settings)
    expected = dict(plan["manifest"]["policy"], enabled=True)
    # Compare parsed values, including all limits, model, hashes and expiry.
    if policy != ai_usage.Policy.model_validate(expected):
        raise Problem("ai_policy")
    return policy


def write_json(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2, default=str)
        file.write("\n")


def accounting(db, pilot_id, digest):
    with db.connect() as conn:
        rows = conn.execute("""SELECT id, status, model, policy_version, price_version, input_tokens,
            output_tokens, cached_tokens, reserved_usd, accounted_usd FROM ai_usage
            WHERE pilot_id=%s AND payload_hash=%s AND status <> 'cancelled'""", (pilot_id, digest)).fetchall()
    if len(rows) != 1 or rows[0]["status"] != "succeeded":
        raise Problem("ai_usage_unknown")
    return rows[0]


def execute(settings, approval_path, *, confirmed=False, transport_factory=OpenAIResponses):
    if not confirmed:
        raise Problem("ai_policy")
    plan = prepare()
    policy = validate_approval(plan, settings, approval_path)
    if not settings.openai_api_key.get_secret_value().strip():
        raise Problem("ai_policy")
    db = Database(settings)
    # Even an interrupted or cancelled attempt requires a new separately approved pilot.
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM ai_usage WHERE pilot_id=%s LIMIT 1", (policy.pilot_id,)).fetchone():
            raise Problem("ai_retry")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    try:
        write_json(OUTPUT / "started.json", {"manifest_sha256": plan["manifest_sha256"], "status": "started"})
    except FileExistsError:
        raise Problem("ai_retry") from None
    state = {"manifest_sha256": plan["manifest_sha256"], "results": [], "status": "started"}
    configured = settings.model_copy(update={"openai_model": MODEL, "openai_max_output_tokens": MAX_OUTPUT})
    constraints = {"policy": policy, "price_version": plan["manifest"]["price_version"],
                   "rates": {key: Decimal(value) for key, value in
                             plan["manifest"]["rates_usd_per_million"].items()}}
    try:
        transport = transport_factory(configured)
        for request in plan["manifest"]["requests"]:
            # Recheck approval and the live policy before each call.
            if prepare() != plan:
                raise Problem("ai_policy")
            validate_approval(plan, settings, approval_path)
            payload = request["payload"]
            result = transport.respond(payload["turns"], payload["instructions"], operation="technical",
                                       pilot_once=True, pilot_constraints=constraints, service_tier="default")
            if result.error_code:
                raise Problem(result.error_code)
            usage = accounting(db, policy.pilot_id, request["sha256"])
            record = {"mode": request["mode"], "sha256": request["sha256"], "answer": result.text,
                      "model": result.model, "input_tokens": result.input_tokens,
                      "output_tokens": result.output_tokens, "total_tokens": result.total_tokens, "usage": usage}
            write_json(OUTPUT / (request["mode"] + ".json"), record)
            state["results"].append({"mode": request["mode"], "sha256": request["sha256"], "usage": usage})
        state["status"] = "succeeded"
    except Exception as error:
        state["status"] = "stopped"
        state["error_code"] = error.code if isinstance(error, Problem) else "pilot_failed"
        write_json(OUTPUT / "result.json", state)
        raise Problem(state["error_code"] if isinstance(error, Problem) else "ai_usage_unknown") from None
    write_json(OUTPUT / "result.json", state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare", help="Print exact requests, hashes, prices and reserves without network")
    sub.add_parser("draft", help="Write disabled policy and unapproved local review files")
    run = sub.add_parser("run", help="Send the approved pair once")
    run.add_argument("--approval", type=Path, required=True)
    run.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(json.dumps(prepare(), ensure_ascii=False, indent=2))
        elif args.command == "draft":
            plan = prepare()
            OUTPUT.mkdir(parents=True, exist_ok=True)
            files = ("plan.json", "policy-draft.json", "approval-draft.json")
            if any((OUTPUT / name).exists() for name in files):
                raise Problem("ai_retry")
            write_json(OUTPUT / files[0], plan)
            write_json(OUTPUT / files[1], plan["manifest"]["policy"])
            write_json(OUTPUT / files[2], {"approved": False, "manifest_sha256": plan["manifest_sha256"],
                                         "approved_at": None})
            print("Черновики сохранены в .local/ai-quality-pilot. Доступ выключен.")
        else:
            execute(Settings(_env_file=ROOT / ".env"), args.approval, confirmed=args.confirm)
            print("Пилот завершён. Результаты сохранены в .local/ai-quality-pilot.")
    except Problem as error:
        parser.exit(1, f"Пилот остановлен: {error.code}\n")
    except Exception:
        parser.exit(1, "Пилот остановлен: pilot_failed. Проверьте локальный журнал учёта.\n")


if __name__ == "__main__":
    main()
