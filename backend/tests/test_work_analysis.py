from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import jobs, work_analysis as work
from app.dependencies import local_profile
from app.errors import Problem
from app.main import create_app
from app.work_adapters import FixtureAnalyzer, FixtureEmbeddings
from conftest import ORIGIN
from test_library import epub, process_next, upload


def ready_book(client, db, data=None, name="test.epub"):
    response = upload(client, name, data or epub())
    assert response.status_code == 200
    process_next(db)
    return "/api/books/" + response.json()["book"]["id"]


def finish(db):
    claim = jobs.claim_job(db)
    assert claim["type"] == "work"
    work.process(db, claim)
    return claim


def test_split_unicode_and_stable_positions():
    source = ("Маяк 🌊 светит.\n\n" * 140) + "Конец."
    for size in (800, 1400):
        pieces = list(work.split_text(source, size, size // 8))
        assert pieces == list(work.split_text(source, size, size // 8))
        assert pieces[0][0] == 0 and pieces[-1][1] == len(source)
        assert all(source[a:b] == text and b - a <= size for a, b, text in pieces)
        assert all(a < c <= b for (a, b, _), (c, _, _) in zip(pieces, pieces[1:]))


def test_analysis_search_reuse_and_versions(client, db):
    path = ready_book(client, db)
    first = client.post(path + "/work", json={"genre": "fiction", "chunk_size": 800})
    assert first.status_code == 202, first.text
    run = first.json()["id"]
    assert client.post(path + "/work", json={"genre": "fiction", "chunk_size": 1400}).status_code == 409
    assert client.post(path + f"/work/{run}/search", json={"query": "маяк"}).status_code == 409
    finish(db)
    result = client.get(path + "/work").json()[0]
    assert result["status"] == "ready" and result["total"] == result["indexed"] == result["analyzed"] == 2
    assert result["result"]["summary"] and isinstance(result["result"]["themes"], list)
    for claim in result["result"]["claims"]:
        chunk = client.get(path + f"/work/{run}/chunks/" + claim["chunk_id"]).json()
        assert claim["quote"] in chunk["content"]
        original = client.get(path + "/sections/" + chunk["section_id"]).json()["content"]
        assert original[chunk["start_char"]:chunk["end_char"]] == chunk["content"]
    search = client.post(path + f"/work/{run}/search", json={"query": "Текст Б", "limit": 1})
    assert search.status_code == 200 and "Текст Б" in search.json()[0]["content"]
    again = client.post(path + "/work", json={"genre": "fiction", "chunk_size": 800}).json()
    assert again["id"] == run and again["status"] == "ready"
    second = client.post(path + "/work", json={"genre": "philosophy", "chunk_size": 1400}).json()
    assert second["id"] != run and second["version"] == 2
    finish(db)
    assert len(client.get(path + "/work").json()) == 2
    assert client.post(path + "/reprocess").status_code == 200
    process_next(db)
    assert len(client.get(path + "/work").json()) == 2
    assert client.delete(path).status_code == 204
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM work_chunks").fetchone()["n"] == 0


def test_explicit_new_version_preserves_previous_analysis(client, db):
    path = ready_book(client, db)
    first = client.post(path + "/work", json={"genre": "fiction"}).json()
    finish(db)
    before = client.get(path + "/work").json()[0]
    second = client.post(path + "/work", json={"genre": "fiction", "new_version": True})
    assert second.status_code == 202
    assert second.json()["id"] != first["id"] and second.json()["version"] == 2
    finish(db)
    versions = client.get(path + "/work").json()
    assert versions[1] == before
    for claim in versions[0]["result"]["claims"]:
        chunk = client.get(path + f"/work/{versions[0]['id']}/chunks/" + claim["chunk_id"]).json()
        assert claim["quote"] in chunk["content"]


def test_owner_and_vector_compatibility(client, db, stub):
    path = ready_book(client, db)
    run = client.post(path + "/work", json={}).json()["id"]
    finish(db)
    with db.connect() as conn:
        other_id = conn.execute("INSERT INTO users (username) VALUES ('work-other') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": other_id}
    other = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert other.get(path + "/work").status_code == 404
    assert other.post(path + "/work", json={}).status_code == 404
    assert other.post(path + f"/work/{run}/search", json={"query": "test"}).status_code == 404
    db.settings.work_embedding_dimensions = 128
    response = client.post(path + f"/work/{run}/search", json={"query": "test"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "work_vector"
    with pytest.raises(Problem, match="work_vector"):
        work.validate_vector([float("nan")] * 64, 64)


def test_fixture_links_repeated_concepts_and_external_requires_approval(db):
    from app.work_adapters import adapters
    from uuid import uuid4
    analyzer = FixtureAnalyzer()
    chunks = []
    for text in ("A lighthouse stood on the shore.", "The lighthouse shone at dawn."):
        chunk_id = str(uuid4())
        analysis = analyzer.analyze({"id": chunk_id, "content": text}, [], "fiction")
        chunks.append({"id": chunk_id, "analysis": analysis.model_dump(mode="json")})
    model = analyzer.synthesize(chunks, "fiction")
    assert "маяк" in model.themes and len(model.connections) == 1
    assert {str(i) for i in model.connections[0].chunk_ids} == {c["id"] for c in chunks}
    db.settings.work_provider = "openai"
    db.settings.work_analysis_model = "not-used"
    db.settings.work_embedding_model = "not-used"
    with pytest.raises(Problem, match="work_config"):
        adapters(db.settings)


def test_bad_quote_retry_keeps_checkpoints(client, db, monkeypatch):
    path = ready_book(client, db)
    run = client.post(path + "/work", json={}).json()["id"]
    original = FixtureAnalyzer.analyze
    calls = []

    def broken(self, chunk, previous, genre):
        calls.append(chunk["id"])
        result = original(self, chunk, previous, genre)
        if len(calls) == 2:
            result.claims[0].quote = "Нет такой цитаты"
        return result

    monkeypatch.setattr(FixtureAnalyzer, "analyze", broken)
    claim = jobs.claim_job(db)
    with pytest.raises(Problem, match="work_invalid"):
        work.process(db, claim)
    work.fail(db, claim, "work_invalid")
    failed = client.get(path + "/work").json()[0]
    assert failed["status"] == "failed" and failed["analyzed"] == 1
    assert client.post(path + "/work", json={}).json()["id"] == run
    finish(db)
    assert calls.count(calls[0]) == 1
    assert client.get(path + "/work").json()[0]["status"] == "ready"


def test_delete_during_external_step_cannot_resurrect(client, db, monkeypatch):
    path = ready_book(client, db)
    client.post(path + "/work", json={})
    entered, release = Event(), Event()
    original = FixtureEmbeddings.embed

    def slow(self, text):
        entered.set()
        assert release.wait(10)
        return original(self, text)

    monkeypatch.setattr(FixtureEmbeddings, "embed", slow)
    claim = jobs.claim_job(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(work.process, db, claim)
        assert entered.wait(10)
        try:
            assert client.delete(path).status_code == 204
        finally:
            release.set()
        task.result(timeout=10)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM work_runs").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM jobs WHERE type='work'").fetchone()["n"] == 0


def test_upgrade_005_preserves_book(test_settings):
    from app.db import Database, MIGRATIONS, migrate
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in range(1, 6):
            conn.execute(next(MIGRATIONS.glob(f"{version:03d}_*.sql")).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
        owner = conn.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
        book = conn.execute("""INSERT INTO books (id,owner_id,title,author,format,original_name,size_bytes,sha256,storage_key,status)
                               VALUES (%s,%s,'Старая книга','Автор','txt','old.txt',4,%s,%s,'ready')
                               RETURNING id""", (uuid4(), owner, "a" * 64, uuid4())).fetchone()["id"]
    migrate(db)
    with db.connect() as conn:
        assert conn.execute("SELECT title FROM books WHERE id=%s", (book,)).fetchone()["title"] == "Старая книга"
