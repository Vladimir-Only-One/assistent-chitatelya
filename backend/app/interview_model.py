import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ValidationError

from .errors import Problem
from .interview_contracts import Analysis, CompanionAnswer, Plan, Proposal
from .interview_prompts import ANALYST_V1, COMPANION_V1, PLANNER_V1
from .llm import Completion, OpenAIResponses


ROLES = {"planner": (PLANNER_V1, Plan), "companion": (COMPANION_V1, CompanionAnswer), "analyst": (ANALYST_V1, Analysis)}


class InterviewModel(Protocol):
    def run(self, role: str, data: dict) -> Completion: ...


class OpenAIInterview:
    name = "openai"

    def __init__(self, transport: OpenAIResponses):
        self.transport = transport

    def run(self, role: str, data: dict) -> Completion:
        instructions, contract = ROLES[role]
        return self.transport.respond([{"role": "user", "content": json.dumps(data, ensure_ascii=False)}], instructions, operation="interview",
                                      structured_format={"type": "json_schema", "name": f"interview_{role}_v1", "strict": True,
                                                         "schema": contract.model_json_schema()})


class FixtureInterview:
    name = "fixture"

    def run(self, role: str, data: dict) -> Completion:
        if role == "planner":
            topics = data["interests"]
            pair = sorted(topic["id"] for topic in topics[:2])
            intersection = len(pair) == 2 and not data["discussed"] and pair not in data["declined_pairs"]
            chosen = topics[:2] if intersection else topics[:1]
            result = dict(topic_ids=[row["id"] for row in chosen], label=" и ".join(row["name"] for row in chosen)[:120] or "Цель разговора",
                          kind="dilemma" if chosen else "example", sensitive=False,
                          explanation="Связь с темами, которые вы отметили." if chosen else "Уточнить направление разговора.")
        elif role == "companion":
            plan = data.get("plan")
            scenario = data.get("scenario", "general")
            if scenario != "general":
                questions = {
                    "inquiry": ["Как вы формулируете главный вопрос?", "Какие предпосылки стоит проверить?",
                                "Какой пример помог бы проверить ответ?"],
                    "argument": ["Как вы сформулируете тезис?", "Какие основания поддерживают тезис?",
                                 "Какое возражение стоит рассмотреть?"],
                    "debate": ["Какие позиции вы хотите рассмотреть?", "В каких условиях каждая позиция убедительна?",
                               "Где проходят границы применимости этих позиций?"],
                }
                turn = data.get("scenario_turn", 0)
                latest = data["messages"][-1]["content"].casefold()
                lead = ("Вы обозначили возражение." if "не соглас" in latest else
                        "Вы указали причину." if "потому" in latest or "основан" in latest else
                        "Учитываю вашу формулировку.")
                result = (dict(text=lead, question=questions[scenario][turn])
                          if turn < 3 else dict(text="Основные шаги пройдены. Можно сменить тему или завершить беседу.", question=None))
            elif data.get("mode") == "discussion":
                turn = sum(m["role"] == "user" for m in data["messages"])
                result = (dict(text="Вашу мысль можно сопоставить с исходным фрагментом.",
                               question="Как вы сформулировали бы эту мысль иначе?") if turn == 1 else
                          dict(text="Ваше уточнение можно сохранить отдельно от эссе. Можно продолжить или завершить обсуждение.", question=None))
            elif not plan:
                result = dict(text="Можно рассмотреть конкретный пример, связанный с вашей репликой.", question="Какой пример вы хотели бы обсудить?")
            elif plan["kind"] == "clarify":
                result = dict(text="Начнём с ваших интересов.", question="Какие направления или конкретные вопросы вам сейчас интересны?")
            else:
                topics = [topic for topic in data["interests"] if topic["id"] in plan["topic_ids"]]
                critical = any(any("критик" in motive.casefold() for motive in topic["motives"]) for topic in topics)
                step = data["companion_turn"]
                if step >= 4:
                    latest = data["messages"][-1]["content"].strip().replace("?", "").replace("？", "")[:100]
                    result = dict(text=f"Вы сказали: «{latest}». Предыдущую ветку можно завершить.",
                                  question="Какую мысль из этой реплики вы хотели бы обсудить дальше?")
                elif critical and step == 0:
                    result = dict(text="Возьмём идею, которую вы хотите рассмотреть критически.",
                                  question="Какое обстоятельство могло бы показать, что эта идея слишком общая?")
                elif critical:
                    result = dict(text="Проверим границы этой идеи на примере.",
                                  question=("Какой пример мог бы её опровергнуть?" if step == 1 else
                                            "Какие данные помогли бы оценить этот пример?"))
                    if step == 3:
                        result = dict(text="Мы обозначили условия проверки идеи. Можно перейти к другой теме.", question=None)
                elif not topics and "честн" not in data["messages"][-1]["content"].casefold() and step == 0:
                    result = dict(text="Возьмём направление из вашей реплики.", question="В какой конкретной ситуации этот вопрос становится важным?")
                elif step == 0:
                    result = dict(text="Представьте вымышленную ситуацию: честный ответ может расстроить друга.",
                                  question="Как бы вы поступили в этой ситуации?")
                elif step == 1:
                    result = dict(text="Изменим условие: у собеседника есть возможность ответить на правду действием.",
                                  question="Как изменится ваше решение?")
                elif step == 2:
                    result = dict(text="Вы связали решение с последствиями поступка.",
                                  question="Какие последствия могли бы изменить ваш выбор?")
                else:
                    result = dict(text="Мы рассмотрели выбор и его последствия. Эту ветку можно завершить.", question=None)
        else:
            last = data["user_messages"][-1]
            result = dict(candidates=[])
            if last["content"].casefold().startswith("уточняю:") and data.get("targets"):
                target = data["targets"][0]
                content = last["content"].split(":", 1)[1].strip()
                if content:
                    result["candidates"] = [dict(kind=target["kind"], content=content[:1200], origin="direct_statement",
                        evidence_ids=[last["id"]], conditions=None, valid_from=None, valid_until=None,
                        clarification="Уточнение по прямой реплике пользователя.",
                        target_id=target["id"], target_version=target["version"])]
            elif last["content"].casefold().startswith(("я считаю", "для меня", "мне важно")):
                result["candidates"] = [dict(kind="belief", content=last["content"][:1200], origin="direct_statement",
                    evidence_ids=[last["id"]], conditions=None, valid_from=None, valid_until=None, clarification=None,
                    target_id=None, target_version=None)]
        return Completion(json.dumps(result, ensure_ascii=False), "fixture-interview-v1")


@dataclass
class Usage:
    check_active: Callable[[], None] | None = None
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    measured: bool = False

    def read(self, provider: InterviewModel, role: str, data: dict) -> BaseModel:
        if self.check_active is not None:
            self.check_active()
        answer = provider.run(role, data)
        self.model = answer.model
        if answer.total_tokens is not None:
            self.measured = True
            self.input_tokens += answer.input_tokens or 0
            self.output_tokens += answer.output_tokens or 0
            self.total_tokens += answer.total_tokens
        if answer.error_code:
            raise Problem(answer.error_code)
        try:
            return ROLES[role][1].model_validate_json(answer.text)
        except ValidationError:
            raise Problem("interview_response_invalid") from None


@dataclass(frozen=True)
class Result:
    text: str
    state: dict
    candidates: list[Proposal]


def signature(plan):
    return (set(plan["topic_ids"]), plan["label"].casefold() if not plan["topic_ids"] else "", plan["sensitive"])


def analyze(provider, usage, user_rows, messages, portrait):
    analysis = usage.read(provider, "analyst", {"user_messages": user_rows, "messages": messages, "targets": portrait})
    evidence = {UUID(message["id"]) for message in user_rows}
    targets = {UUID(row["id"]): row["version"] for row in portrait}
    if any(not set(item.evidence_ids) <= evidence or (item.target_id is not None and targets.get(item.target_id) != item.target_version)
           for item in analysis.candidates):
        raise Problem("interview_response_invalid")
    return analysis.candidates


def generate(provider: InterviewModel, usage: Usage, session: dict, messages: list[dict], context: dict) -> Result:
    mode = session["mode"]
    state = dict(session.get("state", {}))
    discussed = state.get("discussed", [])
    user_rows = [message for message in messages if message["role"] == "user"]
    if context.get("discussion"):
        data = {"mode": "discussion", "messages": messages, "source_context": context["discussion"],
                "portrait": context["portrait"], "plan": None, "sensitive_allowed": False}
        answer = usage.read(provider, "companion", data)
        candidates = analyze(provider, usage, user_rows, messages, context["portrait"])
        return Result("\n\n".join(part for part in (answer.text, answer.question) if part), state, candidates)
    if session.get("scenario", "general") != "general" and mode in ("free", "private"):
        turn = state.get("scenario_turn", 0)
        answer = usage.read(provider, "companion", {"mode": mode, "scenario": session["scenario"], "scenario_turn": turn,
                            "goal": session["goal"], "messages": messages, "portrait": context["portrait"],
                            "plan": None, "sensitive_allowed": False})
        candidates = analyze(provider, usage, user_rows, messages, context["portrait"]) if mode == "free" else []
        state["scenario_turn"] = turn + 1
        return Result("\n\n".join(part for part in (answer.text, answer.question) if part), state, candidates)
    if mode != "interview":
        answer = usage.read(provider, "companion", {"mode": mode, "messages": messages, "goal": session["goal"],
                            "portrait": context["portrait"], "plan": None, "sensitive_allowed": False})
        return Result("\n\n".join(part for part in (answer.text, answer.question) if part), state, [])

    declined_pairs = state.get("declined_pairs", [])
    data = {"goal": session["goal"], "messages": messages, "interests": context["interests"],
            "portrait": context["portrait"], "discussed": discussed, "declined_pairs": declined_pairs,
            "sensitive_declined": state.get("sensitive_declined", False)}
    plan = usage.read(provider, "planner", data).model_dump()
    allowed = state.get("allowed")
    if allowed:
        plan = allowed
    allowed_ids = {topic["id"] for topic in context["interests"]}
    denied = context["blocked_labels"] | set(state.get("declined_labels", []))
    if (len(set(plan["topic_ids"])) != len(plan["topic_ids"]) or not set(plan["topic_ids"]) <= allowed_ids
            or sorted(plan["topic_ids"]) in declined_pairs
            or any(label in plan["label"].casefold() for label in denied)
            or (plan["sensitive"] and state.get("sensitive_declined"))):
        plan = dict(topic_ids=[], label="Цель разговора", kind="clarify", sensitive=False, explanation="Уточнить направление разговора.")
        allowed = None

    needs_permission = plan["sensitive"] or plan["kind"] == "new_topic" or len(plan["topic_ids"]) > 1
    if needs_permission and (not allowed or signature(allowed) != signature(plan)):
        state["pending"] = plan
        label = plan["label"].replace("?", "").replace("？", "")
        question = "Можно задать откровенный вопрос?" if plan["sensitive"] else f"Хотите обсудить тему «{label}»?"
        return Result(question, state, [])

    previous_answers = [message["content"] for message in messages if message["role"] == "assistant"]
    legacy_turn = min(len(previous_answers), 4)
    if any("Изменим условие:" in answer for answer in previous_answers):
        legacy_turn = max(legacy_turn, 2)
    turn = state.get("companion_turn", legacy_turn)
    answer = usage.read(provider, "companion", {**data, "plan": plan, "mode": mode, "companion_turn": turn,
                                                "sensitive_allowed": bool(allowed and allowed["sensitive"])})
    response = "\n\n".join(part for part in (answer.text, answer.question) if part)
    if any(label in response.casefold() for label in denied):
        response = "Что вы хотели бы обсудить дальше?"
    state.update(active_plan=plan, discussed=list(dict.fromkeys([*discussed, *plan["topic_ids"]]))[-60:])
    state["companion_turn"] = turn + 1
    state.pop("allowed", None)
    analysis = usage.read(provider, "analyst", {"user_messages": user_rows, "messages": messages, "targets": context["portrait"]})
    evidence = {UUID(message["id"]) for message in user_rows}
    targets = {UUID(row["id"]): row["version"] for row in context["portrait"]}
    if any(not set(item.evidence_ids) <= evidence or (item.target_id is not None and targets.get(item.target_id) != item.target_version)
           for item in analysis.candidates):
        raise Problem("interview_response_invalid")
    return Result(response, state, analysis.candidates)
