from dataclasses import dataclass
from typing import Protocol, TypedDict

import openai

from .config import Settings
from .errors import Problem
from .ai_usage import metered_call

INSTRUCTIONS = "Это технический тест. Ответь кратко на вымышленное сообщение. Не формируй портрет пользователя."


class Turn(TypedDict):
    role: str
    content: str


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    error_code: str | None = None


class LLM(Protocol):
    def answer(self, turns: list[Turn]) -> Completion: ...


class FixtureTechnical:
    def answer(self, turns: list[Turn]) -> Completion:
        return Completion("Локальный тестовый ответ на вымышленное сообщение.", "fixture-technical-v1")


class OpenAIResponses:
    def __init__(self, settings: Settings):
        self.settings = settings

    def answer(self, turns: list[Turn]) -> Completion:
        return self.respond(turns, INSTRUCTIONS)

    def respond(self, turns: list[Turn], instructions: str, *, structured_format=None, operation="technical",
                pilot_once=False, pilot_constraints=None, service_tier=None, reasoning_effort=None) -> Completion:
        settings = self.settings
        if not settings.llm_configured:
            raise Problem("llm_not_configured")
        if pilot_once and service_tier != "default":
            raise Problem("ai_policy")
        if reasoning_effort is not None and operation != "reading_pilot":
            raise Problem("ai_policy")
        try:
            def send():
                with openai.OpenAI(
                    api_key=settings.openai_api_key.get_secret_value().strip(),
                    base_url="https://api.openai.com/v1",
                    timeout=float(min(settings.openai_timeout_seconds, 30) if structured_format else settings.openai_timeout_seconds),
                    max_retries=0,
                ) as client:
                    return client.responses.create(
                        model=settings.openai_model.strip(),
                        instructions=instructions,
                        input=turns,
                        max_output_tokens=settings.openai_max_output_tokens,
                        store=False,
                        **({"text": {"format": structured_format}} if structured_format else {}),
                        **({"service_tier": service_tier} if service_tier else {}),
                        **({"reasoning": {"effort": reasoning_effort}} if reasoning_effort else {}),
                    )

            def usage(response):
                if pilot_once and getattr(response, "service_tier", None) != "default":
                    raise Problem("ai_usage_unknown")
                u = response.usage
                details = getattr(u, "input_tokens_details", None)
                return (response.model, getattr(u, "input_tokens", None), getattr(u, "output_tokens", None),
                        getattr(details, "cached_tokens", None))

            payload = {"turns": turns, "instructions": instructions, "format": structured_format}
            if service_tier:
                payload["service_tier"] = service_tier
            if operation == "reading_pilot":
                payload["store"] = False
                if reasoning_effort:
                    payload["reasoning"] = {"effort": reasoning_effort}
            response = metered_call(settings, operation, settings.openai_model.strip(), payload,
                settings.openai_max_output_tokens, send, usage,
                **({"pilot_once": True, "pilot_constraints": pilot_constraints} if pilot_once else {}))
        except openai.APITimeoutError:
            raise Problem("llm_timeout") from None
        except openai.APIConnectionError:
            raise Problem("llm_network") from None
        except openai.RateLimitError:
            raise Problem("llm_rate_limit") from None
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            raise Problem("llm_auth") from None
        except openai.APIStatusError as error:
            raise Problem("llm_unavailable" if error.status_code >= 500 else "llm_rejected") from None
        except openai.APIError:
            raise Problem("llm_unavailable") from None

        answer = response.output_text.strip()
        successful = bool(answer) and response.status == "completed"
        usage = response.usage
        return Completion(
            answer if successful else "", response.model,
            None if usage is None else usage.input_tokens,
            None if usage is None else usage.output_tokens,
            None if usage is None else usage.total_tokens,
            None if successful else "llm_rejected",
        )
