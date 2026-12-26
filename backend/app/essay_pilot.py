"""Offline preparation and explicitly approved, one-shot synthetic essay pilot."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from . import ai_usage
from .config import Settings
from .db import Database
from .errors import Problem
from .llm import OpenAIResponses
from .local_operations import private_directory, runtime_config
from .quality_pilot import accounting, json_bytes, write_json
from .reading_contracts import EssayDraft
from .reading_verify import SourceVerifier, word_count

ROOT = Path(__file__).resolve().parents[2]
MODEL = "gpt-6-luna"
MAX_OUTPUT = 2048
PILOT_ID = "reading-12-2-v1"
EXPIRES = "2027-01-02T00:00:00Z"
GOAL = "Различи наблюдаемые действия и возможные мотивы героев у старой переправы."
TEXTS = (
    "У старой переправы через вымышленную реку Лиску стояла деревянная будка. "
    "В начале осени смотрительница Нера нашла на ступенях мокрую тетрадь. "
    "На первой странице были отмечены часы отправления, но последняя строка оставалась пустой. "
    "Нера отнесла тетрадь в будку и положила её возле печи. "
    "К вечеру поднялся ветер, а на другом берегу собрались трое путников. "
    "Они держали свёртки над головой и время от времени смотрели на воду. "
    "Нера не позвала их в лодку. Она открыла ставни будки и выставила на подоконник фонарь.",
    "Лодочник Тавр вернулся с нижней пристани и увидел свет в окне. "
    "Он привязал лодку к столбу, затем проверил узел на верёвке. "
    "Нера показала ему тетрадь и спросила, кто записывал часы. "
    "Тавр ответил, что не знает, и предложил подождать, пока стихнет ветер. "
    "Он поставил на стол кружку, но пить не стал. "
    "С другого берега донёсся короткий свист. Тавр вышел на ступени и поднял руку. "
    "Путники остались на месте. Рассказ не сообщает, поняли ли они этот жест.",
    "Нера взяла мел и написала на наружной доске время следующей проверки воды. "
    "Она не обещала, что лодка отправится в этот час. "
    "Затем она перенесла фонарь с окна на стол, чтобы рассмотреть пустую строку. "
    "В косом свете на бумаге проступила вмятина от пера, но букв разобрать не удалось. "
    "Тавр сказал, что утром доску можно будет вытереть. Нера оставила мел рядом с дверью. "
    "Ветер усилился, и оба закрыли ставни. Свет снаружи больше не был виден.",
    "Утром ветер ослаб. Один из путников подошёл к воде и показал на доску. "
    "Тавр прочитал надпись вслух, хотя указанное время уже прошло. "
    "Нера снова открыла ставни и положила тетрадь на сухую полку. "
    "Тавр отвязал лодку только после того, как проверил уровень воды у столба. "
    "Путники дождались его сигнала и подошли ближе к берегу. "
    "Рассказ заканчивается у пристани и не сообщает, состоялась ли переправа. "
    "Почему Нера сохранила тетрадь и что именно означала пустая строка, остаётся неизвестным.",
)
CHUNK_IDS = tuple(f"00000000-0000-4000-8000-00000012020{i}" for i in range(1, 5))
CONTEXT = {"id": "00000000-0000-4000-8000-000000120210", "version": 1,
           "origin": "direct_statement", "confirmation": "confirmed",
           "content": "Мне интересно, как люди сообщают друг другу о риске и обозначают границы обещаний."}
INSTRUCTIONS = (
    "Напиши связное эссе на русском по вымышленному тексту, 275–550 слов в paragraphs. "
    "Для каждого абзаца укажи UUID опорных фрагментов в sources. "
    "Отделяй события от предположений о мотивах, не добавляй событий. "
    "Добавь ремарки meaning, interpretation и question с индексом абзаца от нуля, "
    "обязательным chunk_id из sources этого абзаца и соответствующим provenance: book, interpretation, reflection. "
    "Цитаты необязательны, при наличии воспроизводи дословно из указанного фрагмента, "
    "суммарно не более 1200 символов. При пустом context не добавляй personal. "
    "При непустом context добавь одну ремарку personal с provenance portrait, "
    "точными context_id и context_version. У personal также обязателен ненулевой chunk_id: "
    "скопируй UUID опорного фрагмента из sources указанного абзаца. "
    "context_id обозначает элемент портрета и не заменяет chunk_id. "
    "Используй только этот контекст как возможный акцент. "
    "Для остальных ремарок context_id и context_version равны null. "
    "Неиспользуемые nullable поля заполни null. Укажи ограничения в limitations."
)
FACTS = (
    "Нера нашла мокрую тетрадь; последняя строка пуста.",
    "Тавр проверил узел и поднял руку; понимание жеста не установлено.",
    "Нера написала время проверки воды, не обещая отправления.",
    "Вмятина видна, буквы не прочитаны; мотив сохранения тетради неизвестен.",
    "Утром Тавр проверил уровень воды; факт переправы не сообщается.",
)
RUBRIC = (
    "Полезность и связность: отдельно 0–2 (0 отсутствует, 1 частично, 2 полноценно).",
    "Проверить факты, UUID, дословность цитат, объём и отсутствие выдуманных событий.",
    "Проверить отделение интерпретаций от фактов, отсутствие обрывов и повторов.",
    "Сравнить акценты: neutral без портрета, moderate только с выбранным элементом.",
    "Одна пара ответов не доказывает устойчивый эффект персонализации.",
)


def provider_schema():
    # Provider supports a subset of JSON Schema. Local Pydantic validation retains all bounds.
    omitted = {"title", "description", "default", "minLength", "maxLength", "minItems",
               "maxItems", "minimum", "maximum", "pattern", "format"}

    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k not in omitted}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value

    schema = clean(EssayDraft.model_json_schema())
    # Every pilot note must refer to a supplied chunk, including personal notes.
    # The general EssayDraft contract also supports source-free external notes.
    schema["$defs"]["Note"]["properties"]["chunk_id"] = {"type": "string", "enum": list(CHUNK_IDS)}
    return {"type": "json_schema", "name": "reading_essay_v1", "strict": True, "schema": schema}


def material(context):
    chunks = [{"id": uid, "section_id": f"section-{i}", "version": 1, "start_char": 0,
               "end_char": len(text), "content": text}
              for i, (uid, text) in enumerate(zip(CHUNK_IDS, TEXTS), 1)]
    return {"settings": {"goal": GOAL, "pages": "1-2"}, "genre": "fiction",
            "source_words": sum(map(word_count, TEXTS)), "chunks": chunks, "context": context}


def payload_for(context):
    return {"turns": [{"role": "user", "content": json_bytes(material(context)).decode("utf-8")}],
            "instructions": INSTRUCTIONS, "format": provider_schema(), "service_tier": "default",
            "store": False, "reasoning": {"effort": "none"}}


def prepare():
    version, cap, rates = ai_usage.load_price(MODEL, "responses")
    catalog = json.loads(ai_usage.PRICES.read_text(encoding="utf-8"))
    requests = []
    for mode, context in (("neutral", []), ("moderate", [CONTEXT])):
        payload = payload_for(context)
        encoded = ai_usage.canonical("reading_pilot", MODEL, payload, MAX_OUTPUT)
        bound = len(encoded) + 4096
        if bound > cap:
            raise Problem("ai_budget")
        reserve = ai_usage.cost(bound, MAX_OUTPUT, 0, rates)
        requests.append({"mode": mode, "payload": payload, "sha256": hashlib.sha256(encoded).hexdigest(),
                         "input_bound": bound, "reserve_usd": str(reserve)})
    if sum(Decimal(r["reserve_usd"]) for r in requests) > Decimal("1"):
        raise Problem("ai_budget")
    policy = {"version": PILOT_ID, "pilot_id": PILOT_ID, "enabled": False, "expires_at": EXPIRES,
              "budget_usd": "1.00", "max_requests": 2, "permissions": [{
                  "operation": "reading_pilot", "model": MODEL, "max_input_tokens": cap,
                  "max_output_tokens": MAX_OUTPUT, "max_cost_usd": "1.00",
                  "payload_hashes": [r["sha256"] for r in requests]}]}
    manifest = {"model": MODEL, "operation": "reading_pilot", "max_output_tokens": MAX_OUTPUT,
                "price_version": version, "price_checked_on": catalog["checked_on"],
                "price_source": catalog["models"][MODEL]["source"],
                "rates_usd_per_million": {k: str(v) for k, v in rates.items()},
                "expires_at": EXPIRES, "policy": policy, "expected_facts": FACTS,
                "evaluation": RUBRIC, "requests": requests}
    return {"manifest": manifest, "manifest_sha256": hashlib.sha256(json_bytes(manifest)).hexdigest()}


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    manifest_sha256: str
    approved_at: AwareDatetime


def validate_draft(text, mode):
    try:
        draft = EssayDraft.model_validate_json(text)
    except (ValueError, ValidationError):
        raise Problem("reading_invalid") from None
    selected = [] if mode == "neutral" else [CONTEXT]
    stats = SourceVerifier().verify(draft, material(selected))
    kinds = [note.kind for note in draft.notes]
    if not {"meaning", "interpretation", "question"}.issubset(kinds):
        raise Problem("reading_invalid")
    if kinds.count("personal") != len(selected):
        raise Problem("reading_invalid")
    for note in draft.notes:
        if not note.chunk_id or note.chunk_id not in draft.paragraphs[note.paragraph].sources:
            raise Problem("reading_invalid")
    if not draft.limitations:
        raise Problem("reading_invalid")
    return draft, stats


def outside_repository(path):
    path = path.absolute()
    if path != path.resolve() or path == ROOT or ROOT in path.parents:
        raise Problem("ai_policy")
    return path


def draft_files(directory):
    directory = outside_repository(directory)
    plan = prepare()
    private_directory(directory)
    write_json(directory / "plan.json", plan)
    write_json(directory / "policy.json", plan["manifest"]["policy"])
    write_json(directory / "approval.json", {"approved": False,
               "manifest_sha256": plan["manifest_sha256"], "approved_at": None})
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
    expected = ai_usage.Policy.model_validate(dict(plan["manifest"]["policy"], enabled=True))
    if policy != expected:
        raise Problem("ai_policy")
    return policy


def disable_policy(directory, pilot_id):
    """Disable only this pilot's local policy, preserving other fields."""
    path = directory / "policy.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("pilot_id") != pilot_id or not value.get("enabled"):
            return
        value["enabled"] = False
        temporary = directory / "policy.disabled.tmp"
        write_json(temporary, value)
        os.replace(temporary, path)
    except (OSError, ValueError, AttributeError):
        raise Problem("ai_policy") from None


def execute(settings, directory, *, confirmed=False, transport_factory=OpenAIResponses):
    if not confirmed:
        raise Problem("ai_policy")
    directory = outside_repository(directory)
    plan = prepare()
    # Only this process receives the policy path. No application settings are changed.
    configured = settings.model_copy(update={"ai_external_enabled": True, "ai_policy_file": directory / "policy.json",
        "openai_model": MODEL, "openai_max_output_tokens": MAX_OUTPUT})
    policy = validate_approval(plan, configured, directory)
    if not configured.openai_api_key.get_secret_value().strip():
        raise Problem("ai_policy")
    db = Database(configured)
    # Keep a separate lock across the pair; concurrent runners cannot split the pilot.
    with db.connect() as guard:
        if not guard.execute("""SELECT pg_try_advisory_xact_lock(11011202, hashtext(current_schema())) AS locked
                               """).fetchone()["locked"]:
            raise Problem("ai_retry")
        return execute_locked(configured, directory, plan, policy, db, transport_factory)


def execute_locked(configured, directory, plan, policy, db, transport_factory):
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM ai_usage WHERE pilot_id=%s LIMIT 1", (policy.pilot_id,)).fetchone():
            raise Problem("ai_retry")
    try:
        write_json(directory / "started.json", {"manifest_sha256": plan["manifest_sha256"], "status": "started"})
    except FileExistsError:
        raise Problem("ai_retry") from None
    state = {"manifest_sha256": plan["manifest_sha256"], "status": "started", "results": []}
    constraints = {"policy": policy, "price_version": plan["manifest"]["price_version"],
                   "rates": {k: Decimal(v) for k, v in plan["manifest"]["rates_usd_per_million"].items()}}
    try:
        transport = transport_factory(configured)
        for request in plan["manifest"]["requests"]:
            def recheck():
                if prepare() != plan:
                    raise Problem("ai_policy")
                validate_approval(plan, configured, directory)

            recheck()
            payload = request["payload"]
            with ai_usage.reading_pilot_scope(request["sha256"], recheck):
                result = transport.respond(payload["turns"], payload["instructions"],
                    structured_format=payload["format"], operation="reading_pilot", pilot_once=True,
                    pilot_constraints=constraints, service_tier="default", reasoning_effort="none")
            usage = accounting(db, policy.pilot_id, request["sha256"])
            record = {"mode": request["mode"], "sha256": request["sha256"], "model": result.model,
                      "answer": result.text, "input_tokens": result.input_tokens,
                      "output_tokens": result.output_tokens, "total_tokens": result.total_tokens, "usage": usage}
            write_json(directory / (request["mode"] + ".json"), record)
            if result.error_code:
                raise Problem(result.error_code)
            _, stats = validate_draft(result.text, request["mode"])
            state["results"].append({"mode": request["mode"], "sha256": request["sha256"],
                                     "usage": usage, "validation": stats})
        state["status"] = "succeeded"
    except Exception as error:
        state["status"] = "stopped"
        state["error_code"] = error.code if isinstance(error, Problem) else "pilot_failed"
        try:
            with db.connect() as conn:
                state["ledger"] = conn.execute("""SELECT id, payload_hash, status, reserved_usd, accounted_usd,
                    input_tokens, output_tokens, cached_tokens FROM ai_usage WHERE pilot_id=%s
                    ORDER BY created_at, id""", (policy.pilot_id,)).fetchall()
        except Exception:
            state["ledger_unavailable"] = True
        write_json(directory / "result.json", state)
        raise Problem(error.code if isinstance(error, Problem) else "ai_usage_unknown") from None
    finally:
        disable_policy(directory, policy.pilot_id)
    write_json(directory / "result.json", state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare", help="Print the exact plan without network access")
    draft = sub.add_parser("draft", help="Create a new private directory with disabled policy")
    draft.add_argument("--directory", type=Path, required=True)
    run = sub.add_parser("run", help="Run the approved pair once")
    run.add_argument("--directory", type=Path, required=True)
    run.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(json.dumps(prepare(), ensure_ascii=False, indent=2))
        elif args.command == "draft":
            draft_files(args.directory)
            print("Черновики созданы. Политика выключена.")
        else:
            dsn, _, _, _ = runtime_config()
            execute(Settings(_env_file=ROOT / ".env", database_url=dsn), args.directory, confirmed=args.confirm)
            print("Пилот завершён. Результаты сохранены в указанной закрытой папке.")
    except Problem as error:
        parser.exit(1, f"Пилот остановлен: {error.code}\n")
    except Exception:
        parser.exit(1, "Пилот остановлен. Проверьте локальный журнал учёта.\n")


if __name__ == "__main__":
    main()
