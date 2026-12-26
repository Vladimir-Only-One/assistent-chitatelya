from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.db import MIGRATIONS, Database, migrate
from app.errors import Problem
from app.config import Settings
from app.interview_model import FixtureInterview, OpenAIInterview
from app.llm import Completion, OpenAIResponses
from app.main import create_app
from conftest import ORIGIN
from test_interests import add, preference
from test_portrait import basis, edit, get, history, item

pytestmark = pytest.mark.postgres
BASE = "/api/interviews"


class InterviewStub(FixtureInterview):
    def __init__(self):
        self.calls = []
        self.overrides = {}

    def run(self, role, data):
        self.calls.append((role, data))
        if role in self.overrides:
            answer = self.overrides[role](data)
        else:
            answer = json.loads(super().run(role, data).text)
        return Completion(json.dumps(answer, ensure_ascii=False), "interview-test", 10, 4, 14)


@pytest.fixture
def model():
    return InterviewStub()


def interview_client(db, stub, model):
    return TestClient(create_app(db.settings, stub, model), base_url=ORIGIN, headers={"Origin": ORIGIN})


@pytest.fixture
def local(db, stub, model):
    with interview_client(db, stub, model) as client:
        yield client


def start(client, mode="interview", **fields):
    response = client.post(BASE, json={"mode": mode, "acknowledged": True, **fields})
    assert response.status_code == 201, response.text
    result = response.json()
    session = result["session"]
    return f"{BASE}/{session['id']}", session


def send(client, path, text=None, key=None, retry=None, private=False):
    fields = {"request_key": key or str(uuid4())}
    if retry:
        fields["retry_of"] = retry
    else:
        fields["content"] = text
    return client.post(path + "/messages", json=fields, params={"private_session": private})


def propose(data, *, index=-1, **overrides):
    source = data["user_messages"][index]
    return dict(candidates=[dict(kind="belief", origin="direct_statement", content=source["content"], evidence_ids=[source["id"]],
                                 conditions=None, valid_from=None, valid_until=None, clarification=None,
                                 target_id=None, target_version=None) | overrides])


def review(client, path, candidate, decision="accept", **fields):
    return client.post(f"{path}/candidates/{candidate['id']}/review",
                       json={"decision": decision, "version": candidate["version"], **fields})


def test_upgrade_from_003_and_repeat(test_settings, stub, model):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in (1, 2, 3):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
    client = interview_client(db, stub, model)
    dialog = client.post("/api/dialogs", json={"title": "Сохранить старый диалог"}).json()
    path = f"/api/dialogs/{dialog['id']}/messages"
    previous_dialog = client.post(path, json={"request_key": str(uuid4()), "content": "Реплика этапа 01"}).json()
    topic = add(client, "Тема этапа 02")
    previous_topic = preference(client, topic).json()
    previous_item = item(client, sources=[basis()])
    previous_history = history(client, previous_item)
    migrate(db)
    migrate(db)
    assert client.get("/api/ready").json()["ready"]
    assert client.get(path).json() == previous_dialog
    assert previous_topic in client.get("/api/interests").json()
    assert get(client, previous_item) == previous_item
    assert history(client, previous_item) == previous_history
    assert client.get(BASE).json() == []


def test_openai_responses_uses_separate_schemas_and_no_automatic_retries(monkeypatch):
    monkeypatch.setattr("app.llm.metered_call", lambda settings, operation, model, payload, maximum, send, usage: send())
    settings = Settings(openai_api_key="test-key-never-sent", openai_model="test-model")
    sent = []

    def create(**payload):
        sent.append(payload)
        return SimpleNamespace(output_text='{}', status="completed", model="test-model",
                               usage=SimpleNamespace(input_tokens=2, output_tokens=1, total_tokens=3))

    class SDK:
        def __init__(self, *, timeout, max_retries, **_):
            assert 0 < timeout <= 30
            assert max_retries == 0
            self.responses = SimpleNamespace(create=create)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr("app.llm.openai.OpenAI", SDK)
    adapter = OpenAIInterview(OpenAIResponses(settings))
    for role in ("planner", "companion", "analyst"):
        result = adapter.run(role, {"snippet": "Вымышленный текст"})
        payload = sent[-1]
        assert result.total_tokens == 3
        assert payload["store"] is False
        assert payload["model"] == "test-model"
        assert "Вымышленный текст" not in payload["instructions"]
        assert json.loads(payload["input"][0]["content"]) == {"snippet": "Вымышленный текст"}
        contract = payload["text"]["format"]
        assert contract["strict"] is True and contract["name"] == f"interview_{role}_v1"
        assert contract["schema"]["additionalProperties"] is False
    assert len({payload["instructions"] for payload in sent}) == 3


def test_openai_roles_receive_current_history_and_anti_repetition_instructions():
    class Transport:
        def __init__(self):
            self.calls = []

        def respond(self, turns, instructions, **options):
            self.calls.append((json.loads(turns[0]["content"]), instructions))
            return Completion("{}", "test")

    transport = Transport()
    provider = OpenAIInterview(transport)
    history = [{"role": "assistant", "content": "Изменим условие.", "id": str(uuid4())},
               {"role": "user", "content": "Скажу правду при отсутствии угрозы.", "id": str(uuid4())}]
    for role in ("planner", "companion", "analyst"):
        provider.run(role, {"messages": history})
    for payload, instructions in transport.calls:
        assert payload["messages"] == history
        assert "Не повторяй" in instructions
        assert "завершай ветку" in instructions


def test_empty_map_concrete_dilemma_usage_and_idempotence(local, model):
    assert local.post(BASE, json={"mode": "interview", "acknowledged": False}).status_code == 422
    path, session = start(local, goal="Разобраться в дилемме")
    assert "интересны" in session["opening"]
    assert not local.get("/api/dialogs").json()
    assert local.get(f"/api/dialogs/{session['id']}/messages").status_code == 404
    assert local.delete(f"/api/dialogs/{session['id']}").status_code == 404

    key = str(uuid4())
    first = send(local, path, "Я считаю, что честность важна.", key)
    assert first.status_code == 200, first.text
    result = first.json()
    assert "расстроить друга" in result["messages"][-1]["content"]
    assert result["operations"][0]["total_tokens"] == 42
    assert [role for role, _ in model.calls] == ["planner", "companion", "analyst"]
    assert model.calls[0][1]["goal"] == "Разобраться в дилемме"
    assert send(local, path, "Я считаю, что честность важна.", key).json() == result
    assert send(local, path, "Подмена", key).status_code == 409
    next_step = send(local, path, "Сначала проверю обстоятельства.").json()
    assert "Изменим условие" in next_step["messages"][-1]["content"]
    assert next_step["messages"][-1]["content"].count("?") == 1
    candidate, = local.get(path + "/candidates").json()
    assert candidate["evidence"][0]["id"] == result["messages"][0]["id"]
    assert local.get("/api/portrait").json() == []


def test_dilemma_advances_without_repeating_changed_condition(local, model):
    path, _ = start(local)
    answers = [
        "Я считаю, что честность важна.",
        "Нужно учитывать последствия сокрытия правды в будущем.",
        "Если нет угрозы жизни и здоровью, я скажу правду.",
        "Угроза жизни могла бы изменить мой выбор.",
        "На этом достаточно.",
        "Хочу закончить эту ветку.",
    ]
    replies = []
    for index, answer in enumerate(answers):
        response = send(local, path, answer)
        assert response.status_code == 200, response.text
        replies.append(response.json()["messages"][-1]["content"])
        calls = model.calls[index * 3:index * 3 + 3]
        assert [role for role, _ in calls] == ["planner", "companion", "analyst"]
        for _, payload in calls:
            assert payload["messages"][-1]["content"] == answer
            if index:
                assert any(row["role"] == "assistant" and row["content"] == replies[index - 1]
                           for row in payload["messages"])
        assert calls[-1][1]["user_messages"][-1]["content"] == answer
    assert len(set(replies[:5])) == 5
    assert sum("Изменим условие" in reply for reply in replies) == 1
    assert "Какие последствия" in replies[2]
    assert "завершить" in replies[3]
    assert "Как изменится ваше решение" not in replies[2]


def test_existing_dilemma_without_turn_state_advances(local, db):
    path, session = start(local)
    assert send(local, path, "Я считаю, что честность важна.").status_code == 200
    assert send(local, path, "Сначала проверю последствия.").status_code == 200
    with db.connect() as conn:
        conn.execute("UPDATE interview_sessions SET state = state - 'companion_turn' WHERE id = %s", (session["id"],))
    result = send(local, path, "Скажу правду, если нет угрозы жизни.")
    assert result.status_code == 200, result.text
    reply = result.json()["messages"][-1]["content"]
    assert "Какие последствия" in reply and "Изменим условие" not in reply


def test_interests_motives_intersection_and_refusal(local, model):
    nietzsche = add(local, "Ницше")
    narrative = add(local, "Этика поступка")
    hidden = add(local, "Исключённая тема")
    child = add(local, "Исключённый пример", hidden)
    assert preference(local, nietzsche, motives=["Критика взглядов"]).status_code == 200
    assert preference(local, narrative, "potential").status_code == 200
    assert preference(local, hidden, "do_not_discuss").status_code == 200
    assert preference(local, child).status_code == 200
    path, session = start(local)
    assert "отмеченных" in session["opening"]
    first = send(local, path, "Начнём с Ницше.")
    assert first.status_code == 200, first.text
    state = first.json()["session"]
    assert state["pending_permission"]["topic_ids"] == [nietzsche["id"], narrative["id"]]
    assert len(model.calls) == 1
    payload = model.calls[0][1]
    assert {row["name"] for row in payload["interests"]} == {"Ницше", "Этика поступка"}
    assert payload["interests"][0]["motives"] == ["Критика взглядов"]
    assert send(local, path, "Пока без ответа.").status_code == 409
    assert local.post(path + "/topic", json={"decision": "decline", "version": state["version"] - 1}).status_code == 409
    declined = local.post(path + "/topic", json={"decision": "decline", "version": state["version"]})
    assert declined.status_code == 200, declined.text
    result = send(local, path, "Хочу рассмотреть Ницше отдельно.")
    assert result.status_code == 200, result.text
    assert result.json()["session"]["current_topic"]["topic_ids"] == [nietzsche["id"]]
    assert "критически" in result.json()["messages"][-1]["content"]


@pytest.mark.parametrize("decision", ["allow", "decline"])
def test_sensitive_question_requires_permission(local, model, decision):
    model.overrides["planner"] = lambda _: dict(topic_ids=[], label="Личная дилемма", kind="new_topic",
                                                sensitive=True, explanation="Тестовый план")
    path, _ = start(local)
    proposal = send(local, path, "Вымышленная ситуация.").json()
    assert proposal["messages"][-1]["content"] == "Можно задать откровенный вопрос?"
    assert [role for role, _ in model.calls] == ["planner"]
    changed = local.post(path + "/topic", json={"decision": decision, "version": proposal["session"]["version"]})
    assert changed.status_code == 200
    result = send(local, path, "Продолжим общую беседу.")
    assert result.status_code == 200, result.text
    _, companion = model.calls[-2]
    assert companion["sensitive_allowed"] is (decision == "allow")
    assert result.json()["session"]["current_topic"]["sensitive"] is (decision == "allow")


def test_free_opt_in_and_private_no_store(local, db, model, caplog):
    portrait_item = item(local, content="Вымышленный фрагмент портрета")
    secret = "Вымышленная приватная реплика вне экспорта"
    free, first = start(local, "free")
    assert not first["use_portrait"]
    assert send(local, free, "Вымышленная свободная реплика").status_code == 200
    assert model.calls[-1][1]["portrait"] == []
    assert all(role == "companion" for role, _ in model.calls)
    with_portrait, _ = start(local, "free", use_portrait=True)
    assert send(local, with_portrait, "Чем интересен фрагмент?").status_code == 200
    assert [row["id"] for row in model.calls[-1][1]["portrait"]] == [portrait_item["id"]]
    assert local.get(with_portrait + "/candidates").json() == []

    assert local.post(BASE, json={"mode": "private", "use_portrait": True, "acknowledged": True}).status_code == 422
    private, session = start(local, "private", goal="Вымышленная приватная цель")
    marker = str(uuid4())
    result = send(local, private, secret, key=marker, private=True)
    assert result.status_code == 200, result.text
    assert send(local, private, secret, key=marker, private=True).json() == result.json()
    assert model.calls[-1][1]["portrait"] == []
    assert local.get(private).status_code == 404
    assert session["id"] not in local.get(BASE).text
    with db.connect() as conn:
        for table in ("dialogs", "interview_sessions", "messages", "llm_operations"):
            assert conn.execute(f"SELECT count(*) AS n FROM {table} t WHERE to_jsonb(t)::text LIKE ANY(%s)",
                                ([f"%{session['id']}%", f"%{secret}%", "%Вымышленная приватная цель%"],)).fetchone()["n"] == 0
    assert secret not in caplog.text
    assert secret not in local.get("/api/portrait/export").text

    row_id = next(iter(local.app.state.private_interviews.sessions))
    local.app.state.private_interviews.sessions[row_id]["last_activity"] -= 1801
    gone = local.get(private, params={"private_session": True})
    assert gone.status_code == 410 and gone.json()["error"]["code"] == "interview_session_gone"
    assert not local.app.state.private_interviews.sessions


def test_two_owners_and_invalid_evidence(local, db, stub, model):
    from app.dependencies import local_profile

    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users (username) VALUES ('interview-other') RETURNING id").fetchone()["id"]
    other = interview_client(db, stub, model)
    other.app.dependency_overrides[local_profile] = lambda: {"id": owner}
    path, session = start(local)
    first = send(local, path, "Я считаю, что свобода важна.").json()
    candidate, = local.get(path + "/candidates").json()
    foreign, _ = start(other)
    result = send(other, foreign, "Чужая вымышленная реплика.").json()
    private, private_session = start(local, "private")
    other.app.state.private_interviews = local.app.state.private_interviews
    assert other.get(private, params={"private_session": True}).status_code == 410
    assert other.delete(private, params={"private_session": True}).status_code == 410
    assert private_session["id"] not in other.get(BASE).text
    assert session["id"] not in other.get(BASE).text
    assert other.get(path).status_code == 404
    assert other.get(path + "/candidates").status_code == 404
    assert review(other, path, candidate).status_code == 404
    assert other.delete(path).status_code == 404
    for bad in [str(uuid4()), first["messages"][-1]["id"], result["messages"][0]["id"]]:
        model.overrides["analyst"] = lambda data: propose(data, evidence_ids=[bad])
        response = send(local, path, "Ещё одно вымышленное высказывание.")
        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "interview_response_invalid"
    assert local.get(path + "/candidates").json() == [candidate]
    assert local.get("/api/portrait").json() == []


def test_candidate_review_rejection_dedup_and_deletion(local, model):
    path, _ = start(local)
    assert send(local, path, "Я считаю, что важна удаляемая честность.").status_code == 200
    first, = local.get(path + "/candidates").json()
    accepted = review(local, path, first, content="Отредактированная удаляемая позиция.", origin="hypothesis")
    assert accepted.status_code == 200, accepted.text
    target = {"id": accepted.json()["result_id"]}
    adopted = get(local, target)
    assert adopted["content"] == "Отредактированная удаляемая позиция."
    assert adopted["confirmation"] == "unconfirmed"
    assert adopted["sources"][0]["message_id"] == first["evidence"][0]["id"]
    assert review(local, path, first).status_code == 409

    assert send(local, path, "Для меня важна вымышленная смелость.").status_code == 200
    second = next(value for value in local.get(path + "/candidates").json() if value["id"] != first["id"])
    assert review(local, path, second, "reject").json()["status"] == "rejected"
    model.overrides["analyst"] = lambda data: propose(data, index=1)
    assert send(local, path, "Дополнительная реплика.").status_code == 200
    assert len(local.get(path + "/candidates").json()) == 2
    assert local.delete(path).status_code == 204
    assert local.get(path + "/candidates").status_code == 404
    assert local.get(f"/api/portrait/{target['id']}").status_code == 404
    assert "удаляемая" not in local.get("/api/portrait/export").text


def test_candidate_target_conflict_restore_independent_history(local, model):
    independent = item(local, content="Самостоятельная версия А", sources=[basis()])
    path, _ = start(local)
    model.overrides["analyst"] = lambda data: propose(data, target_id=independent["id"], target_version=independent["version"])
    result = send(local, path, "Уточнение из удаляемой беседы.")
    assert result.status_code == 200, result.text
    candidate, = local.get(path + "/candidates").json()
    newer = edit(local, independent, content="Самостоятельная версия Б").json()
    conflict = review(local, path, candidate, content="Отдельный черновик")
    assert conflict.status_code == 409, conflict.text
    assert get(local, independent) == newer
    result = review(local, path, candidate, content="Уточнение из удаляемой беседы.", target_version=newer["version"])
    assert result.status_code == 200, result.text
    assert len(get(local, independent)["sources"]) == 2
    assert history(local, independent)[0]["previous"]["content"] == newer["content"]

    assert local.delete(path).status_code == 204
    restored = get(local, independent)
    assert restored["content"] == newer["content"]
    assert restored["sources"] == newer["sources"]
    changes = history(local, independent)
    assert changes[0]["action"] == "interview_source_removed"
    assert "удаляемой беседы" not in local.get("/api/portrait/export").text


@pytest.mark.parametrize(("code", "status"), [("llm_network", 502), ("llm_rate_limit", 429),
                                                ("interview_response_invalid", 502)])
def test_failure_retry_and_status_after_restart(local, db, stub, model, code, status):
    def fail(_):
        if code == "interview_response_invalid":
            return {"text": "Два вопроса? Сразу?", "question": None}
        raise Problem(code)

    path, _ = start(local, "free")
    model.overrides["companion"] = fail
    response = send(local, path, "Реплика для безопасного повтора.")
    assert response.status_code == status, response.text
    operation = local.get(path).json()["operations"][-1]
    assert response.json()["error"]["code"] == code
    assert operation["status"] == "failed"
    assert local.post(path + "/pause").json()["session"]["status"] == "paused"
    reopened = interview_client(db, stub, model)
    assert reopened.get(path).json()["session"]["status"] == "paused"
    assert send(reopened, path, retry=operation["id"]).status_code == 409
    assert reopened.post(path + "/resume").json()["session"]["status"] == "active"
    del model.overrides["companion"]
    retry_key = str(uuid4())
    repeated = send(reopened, path, key=retry_key, retry=operation["id"])
    assert repeated.status_code == 200, repeated.text
    assert send(reopened, path, key=retry_key, retry=operation["id"]).json() == repeated.json()
    assert len(repeated.json()["messages"]) == 2


@pytest.mark.parametrize("mode", ["interview", "private"])
def test_concurrent_retry_and_late_result_cannot_restore_erased_session(local, model, mode):
    began, release = Event(), Event()

    def slow(_):
        began.set()
        assert release.wait(5)
        return dict(text="Запоздалый вымышленный ответ.", question=None)

    model.overrides["companion"] = slow
    path, session = start(local, mode)
    private = mode == "private"
    key = str(uuid4())
    with ThreadPoolExecutor() as pool:
        later = pool.submit(send, local, path, "История к удалению", key, None, private)
        try:
            assert began.wait(4)
            assert send(local, path, "История к удалению", key, private=private).status_code == 202
            assert send(local, path, "Ещё одна реплика", private=private).status_code == 409
            assert local.delete(path, params={"private_session": private}).status_code == 204
        finally:
            release.set()
        assert later.result().status_code == (410 if private else 404)
    assert session["id"] not in local.get(BASE).text
    assert local.get(path, params={"private_session": private}).status_code == (410 if private else 404)
    assert "analyst" not in [role for role, _ in model.calls]
