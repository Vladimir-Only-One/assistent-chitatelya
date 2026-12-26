from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import openai
import psycopg
import pytest

from app.config import Settings
from app.errors import Problem
from app.llm import OpenAIResponses
from app.main import create_app

from conftest import ORIGIN


def test_host_origin_and_limits_without_database():
    app = create_app(Settings(openai_api_key="fake-private-test-value", openai_model=""))
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/health", headers={"Host": "other.invalid"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "http://other.invalid"}).status_code == 403
    assert client.post("/api/dialogs", json={}).status_code == 403
    assert client.post("/api/dialogs", json={}, headers={"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/dialogs", json={}, headers={"Origin": "null"}).status_code == 403
    assert client.options("/api/dialogs", headers={"Origin": "http://other.invalid"}).status_code == 403
    assert client.get("/api/health").headers.get("Access-Control-Allow-Origin") is None
    response = client.post("/api/dialogs", content="A" * 17000, headers={"Origin": ORIGIN, "Content-Type": "application/json"})
    assert response.status_code == 413
    response = client.post("/api/dialogs", content="fake-private-test-value", headers={"Origin": ORIGIN})
    assert response.status_code == 422
    assert "fake-private-test-value" not in response.text
    assert response.json()["error"]["correlation_id"] == response.headers["X-Correlation-ID"]


def test_unavailable_database_status_is_safe(monkeypatch, caplog):
    app = create_app(Settings(openai_api_key="fake-private-test-value", openai_model="fake-model"))

    def offline():
        raise psycopg.OperationalError("fake-private-test-value")

    monkeypatch.setattr(app.state.db, "connect", offline)
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/health").status_code == 200
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False, "database": False, "schema": False, "worker": False, "llm_configured": True}
    failure = client.get("/api/dialogs")
    assert failure.status_code == 503
    assert failure.json()["error"]["code"] == "database_unavailable"
    assert "fake-private-test-value" not in failure.text + response.text + caplog.text


@pytest.mark.postgres
def test_clean_database_reports_schema_unready(test_settings):
    client = TestClient(create_app(test_settings), base_url=ORIGIN)
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False, "database": True, "schema": False, "worker": False, "llm_configured": False}


class FakeSDK:
    def __init__(self, result):
        self.result = result
        self.options = None
        self.requests = []
        self.responses = SimpleNamespace(create=self.create)

    def __call__(self, **options):
        self.options = options
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def create(self, **fields):
        self.requests.append(fields)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr("app.llm.metered_call", lambda settings, operation, model, payload, maximum, send, usage: send())
    return OpenAIResponses(Settings(openai_api_key="fake-key", openai_model="configured-fixture-model"))


def test_responses_contract_usage_and_no_auto_retry(adapter, monkeypatch):
    sdk = FakeSDK(SimpleNamespace(
        output_text="  Имя — Искра.  ", status="completed", model="returned-model-fixture",
        usage=SimpleNamespace(input_tokens=20, output_tokens=7, total_tokens=27),
    ))
    monkeypatch.setattr(openai, "OpenAI", sdk)
    turns = [{"role": "user", "content": "Синтетический вопрос"}]
    result = adapter.answer(turns)
    assert (result.text, result.model, result.total_tokens) == ("Имя — Искра.", "returned-model-fixture", 27)
    assert sdk.options["max_retries"] == 0 and sdk.options["timeout"] == 30
    assert len(sdk.requests) == 1
    assert sdk.requests[0]["input"] == turns
    assert sdk.requests[0]["model"] == "configured-fixture-model"
    assert sdk.requests[0]["store"] is False and sdk.requests[0]["max_output_tokens"] == 512


def test_incomplete_response_preserves_billable_usage(adapter, monkeypatch):
    sdk = FakeSDK(SimpleNamespace(
        output_text="Часть синтетического ответа", status="incomplete", model="returned-model-fixture",
        usage=SimpleNamespace(input_tokens=20, output_tokens=7, total_tokens=27),
    ))
    monkeypatch.setattr(openai, "OpenAI", sdk)
    result = adapter.answer([{"role": "user", "content": "Синтетический вопрос"}])
    assert (result.text, result.error_code, result.total_tokens) == ("", "llm_rejected", 27)


@pytest.mark.parametrize("error_type,status,code", [
    (openai.APITimeoutError, None, "llm_timeout"),
    (openai.APIConnectionError, None, "llm_network"),
    (openai.RateLimitError, 429, "llm_rate_limit"),
    (openai.AuthenticationError, 401, "llm_auth"),
    (openai.PermissionDeniedError, 403, "llm_auth"),
    (openai.BadRequestError, 400, "llm_rejected"),
    (openai.InternalServerError, 500, "llm_unavailable"),
])
def test_safe_provider_error_mapping(adapter, monkeypatch, error_type, status, code):
    request = httpx.Request("POST", "https://example.invalid")
    error = error_type(request=request) if status is None else error_type(
        "provider details", response=httpx.Response(status, request=request), body={"detail": "private"},
    )
    sdk = FakeSDK(error)
    monkeypatch.setattr(openai, "OpenAI", sdk)
    with pytest.raises(Problem, match=f"^{code}$"):
        adapter.answer([{"role": "user", "content": "Вымышленная проба"}])
    assert len(sdk.requests) == 1
