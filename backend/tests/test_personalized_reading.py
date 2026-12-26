from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import jobs, reading
from app.db import Database, MIGRATIONS, SCHEMA_VERSION, migrate
from app.dependencies import local_profile
from app.errors import Problem
from app.main import create_app
from app.reading_contracts import EssayDraft
from app.reading_model import FixtureReading
from app.reading_verify import SourceVerifier, word_count
from conftest import ORIGIN
from test_work_analysis import finish, ready_book


def setup_book(client, db):
    path = ready_book(client, db)
    run = client.post(path + "/work", json={}).json()["id"]
    finish(db)
    return path, run


def item(client, content="Мне важен выбор и ответственность", **extra):
    response = client.post("/api/portrait", json={"kind": "belief", "origin": "direct_statement",
                                                  "content": content, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def create(client, path, run, **options):
    payload = {"request_key": str(uuid4()), "run_id": run, **options}
    response = client.post(path + "/readings", json=payload)
    assert response.status_code == 202, response.text
    return response.json(), payload


def finish_reading(db):
    claim = jobs.claim_job(db)
    assert claim["type"] == "essay"
    reading.process(db, claim)
    return claim


def test_neutral_personal_snapshots_export_and_deletion(client, db):
    path, run = setup_book(client, db)
    portrait = item(client)
    preview = client.post(path + "/readings/preview", json={"run_id": run, "goal": "Выбор"}).json()
    assert preview["suggested_mode"] == "moderate"
    assert preview["items"][0]["id"] == portrait["id"]
    neutral, _ = create(client, path, run)
    finish_reading(db)
    neutral = client.get(path + "/readings/" + neutral["id"]).json()
    assert neutral["status"] == "ready" and neutral["context"] == []
    assert not any(n["kind"] == "personal" for n in neutral["result"]["notes"])
    choice = {"id": portrait["id"], "version": portrait["version"]}
    personal, payload = create(client, path, run, mode="deep", goal="Выбор", context=[choice])
    assert client.post(path + "/readings", json=payload).json()["id"] == personal["id"]
    assert client.post(path + "/readings", json={**payload, "goal": "Другая цель"}).status_code == 409
    finish_reading(db)
    url = path + "/readings/" + personal["id"]
    saved = client.get(url).json()
    assert saved["status"] == "ready" and saved["context"][0]["version"] == 1
    assert any(n["kind"] == "personal" and n["context_id"] == portrait["id"] for n in saved["result"]["notes"])
    assert saved["result"]["short_source"] and saved["result"]["words"] > 0
    markdown = client.get(url + "/markdown")
    assert markdown.status_code == 200 and "## Ремарки" in markdown.text and "/sections/" in markdown.text
    edited = client.patch("/api/portrait/" + portrait["id"], json={"version": 1, "content": "Выбор изменился"} )
    assert edited.status_code == 200
    assert client.get(url).json()["context"] == saved["context"]
    assert client.get(url).json()["result"] == saved["result"]
    stale = client.post(path + "/readings", json={**payload, "request_key": str(uuid4())})
    assert stale.status_code == 409
    newer, _ = create(client, path, run, mode="moderate", goal="Выбор",
                      context=[{"id": portrait["id"], "version": 2}])
    finish_reading(db)
    assert client.get(path + "/readings/" + newer["id"]).json()["context"][0]["version"] == 2
    assert client.delete("/api/portrait/" + portrait["id"] + "?version=2").status_code == 204
    assert client.get(url).status_code == 404
    assert client.get(path + "/readings/" + newer["id"]).status_code == 404
    assert client.get(path + "/readings/" + neutral["id"]).status_code == 200
    assert client.delete(path).status_code == 204
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM jobs WHERE type='essay'").fetchone()["n"] == 0


def test_context_filter_and_owner_isolation(client, db, stub):
    path, run = setup_book(client, db)
    old = item(client, "Выбор прошлого", actuality="past")
    future = item(client, "Выбор будущего", valid_from="2099-01-01")
    rejected = item(client, "Выбор гипотезы", origin="hypothesis",
                    sources=[{"kind": "manual", "text": "Тестовое основание"}])
    assert client.post("/api/portrait/" + rejected["id"] + "/review",
                       json={"version": 1, "confirmation": "rejected"}).status_code == 200
    assert client.post(path + "/readings/preview", json={"run_id": run, "goal": "Выбор"}).json()["items"] == []
    for entry in (old, future, rejected):
        response = client.post(path + "/readings", json={"request_key": str(uuid4()), "run_id": run,
            "mode": "moderate", "goal": "Выбор", "context": [{"id": entry["id"], "version": 1}]})
        assert response.status_code == 409
    active = item(client)
    assert client.post(path + "/readings", json={"request_key": str(uuid4()), "run_id": run, "mode": "neutral",
        "context": [{"id": active["id"], "version": 1}]}).status_code == 409
    essay, _ = create(client, path, run)
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users (username) VALUES ('reading-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    other = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert other.get(path + "/readings").status_code == 404
    assert other.get(path + "/readings/" + essay["id"]).status_code == 404
    assert other.delete(path + "/readings/" + essay["id"]).status_code == 404
    assert other.get(path + "/readings/" + essay["id"] + "/markdown").status_code == 404


def test_delete_context_during_generation_cannot_publish(client, db, monkeypatch):
    path, run = setup_book(client, db)
    portrait = item(client)
    essay, _ = create(client, path, run, mode="moderate", goal="Выбор",
                      context=[{"id": portrait["id"], "version": 1}])
    entered, release = Event(), Event()
    original = FixtureReading.generate

    def slow(self, material, revision):
        entered.set()
        assert release.wait(10)
        return original(self, material, revision)

    monkeypatch.setattr(FixtureReading, "generate", slow)
    claim = jobs.claim_job(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(reading.process, db, claim)
        assert entered.wait(10)
        try:
            assert client.delete("/api/portrait/" + portrait["id"] + "?version=1").status_code == 204
        finally:
            release.set()
        task.result(timeout=10)
    assert client.get(path + "/readings/" + essay["id"]).status_code == 404
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM jobs WHERE type='essay'").fetchone()["n"] == 0


def test_deleting_dialog_removes_readings_from_historical_portrait_source(client, db):
    path, run = setup_book(client, db)
    dialog = client.post("/api/dialogs", json={"title": "Вымышленная беседа"}).json()["id"]
    sent = client.post(f"/api/dialogs/{dialog}/messages", json={"request_key": str(uuid4()), "content": "Выбор важен"})
    assert sent.status_code == 200
    message = next(m["id"] for m in sent.json()["messages"] if m["role"] == "user")
    portrait = item(client, sources=[{"kind": "message", "message_id": message}])
    essay, _ = create(client, path, run, mode="moderate", goal="Выбор",
                      context=[{"id": portrait["id"], "version": 1}])
    finish_reading(db)
    assert client.patch("/api/portrait/" + portrait["id"], json={"version": 1, "sources": []}).status_code == 200
    assert client.delete("/api/dialogs/" + dialog).status_code == 204
    assert client.get(path + "/readings/" + essay["id"]).status_code == 404


def test_failure_retry_same_essay_and_bounded_generation(client, db, monkeypatch):
    path, run = setup_book(client, db)
    essay, _ = create(client, path, run)
    original = FixtureReading.generate

    def fail_once(self, material, revision):
        if revision == 0:
            raise Problem("reading_invalid")
        return original(self, material, revision)

    monkeypatch.setattr(FixtureReading, "generate", fail_once)
    claim = jobs.claim_job(db)
    with pytest.raises(Problem) as failure:
        reading.process(db, claim)
    reading.fail(db, claim, failure.value.code)
    url = path + "/readings/" + essay["id"]
    assert client.get(url).json()["status"] == "failed"
    assert client.post(url + "/retry").status_code == 202
    finish_reading(db)
    result = client.get(url).json()
    assert result["status"] == "ready" and result["generation_attempts"] == 2
    assert len(client.get(path + "/readings").json()) == 1
    assert client.post(url + "/retry").status_code == 409


def test_verification_quotes_sources_length_and_english():
    chunk, context = str(uuid4()), str(uuid4())
    material = {"chunks": [{"id": chunk, "section_id": str(uuid4()), "start_char": 0, "end_char": 48,
                             "content": "A lighthouse stood on the shore. The storm came."}],
                "context": [{"id": context, "version": 2, "content": "Выбор", "origin": "hypothesis",
                             "confirmation": "unconfirmed"}],
                "settings": {"pages": "3-4", "mode": "deep", "goal": "Общее понимание"},
                "genre": "fiction", "source_words": 9}
    draft = FixtureReading().generate(material, 0)
    metrics = SourceVerifier().verify(draft, material)
    assert metrics["short_source"] and word_count("one два") == 2
    assert draft.notes[0].quote in material["chunks"][0]["content"]
    assert any(n.kind == "personal" and "гипотеза" in n.text for n in draft.notes)
    draft.notes[0].quote = "Invented quotation"
    with pytest.raises(Problem, match="reading_invalid"):
        SourceVerifier().verify(draft, material)
    draft.notes[0].quote = None
    draft.paragraphs[0].sources = [uuid4()]
    with pytest.raises(Problem, match="reading_invalid"):
        SourceVerifier().verify(draft, material)
    draft.paragraphs[0].sources = [chunk]
    material["source_words"] = 1000
    with pytest.raises(Problem, match="reading_length"):
        SourceVerifier().verify(draft, material)


@pytest.mark.parametrize("pages", ["1-2", "3-4", "5-6"])
def test_long_source_respects_word_range(pages):
    chunks = [{"id": str(uuid4()), "section_id": str(uuid4()), "start_char": 0, "end_char": 900,
               "content": ("Маяк освещает берег. Капитан наблюдает свет. " * 22).strip()} for _ in range(35)]
    material = {"chunks": chunks, "context": [], "genre": "fiction", "source_words": 4000,
                "settings": {"pages": pages, "mode": "neutral", "goal": "Общее понимание"}}
    draft = FixtureReading().generate(material, 0)
    metrics = SourceVerifier().verify(draft, material)
    assert metrics["range"][0] <= metrics["words"] <= metrics["range"][1]
    assert not metrics["short_source"]


def test_migration_006_preserves_existing_data(test_settings):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in range(1, 7):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        owner = conn.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
        conn.execute("""INSERT INTO portrait_items (owner_id,kind,content,origin,actuality)
                        VALUES (%s,'belief','Тестовый выбор','direct_statement','current')""", (owner,))
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT content FROM portrait_items WHERE owner_id=%s", (owner,)).fetchone()["content"] == "Тестовый выбор"
        assert conn.execute("SELECT max(version) AS n FROM schema_migrations").fetchone()["n"] == SCHEMA_VERSION
