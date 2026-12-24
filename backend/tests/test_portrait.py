from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db import MIGRATIONS, Database, migrate
from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN

pytestmark = pytest.mark.postgres
BASE = "/api/portrait"


def item(client, **fields):
    response = client.post(BASE, json={"kind": "belief", "content": "Вымышленная позиция", "origin": "direct_statement", **fields})
    assert response.status_code == 201, response.text
    return response.json()


def get(client, row):
    response = client.get(f"{BASE}/{row['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def history(client, row):
    response = client.get(f"{BASE}/{row['id']}/history")
    assert response.status_code == 200, response.text
    return response.json()


def edit(client, row, **fields):
    return client.patch(f"{BASE}/{row['id']}", json={"version": row["version"], **fields})


def review(client, row, status):
    return client.post(f"{BASE}/{row['id']}/review", json={"version": row["version"], "confirmation": status, "reason": "Решение владельца"})


def connect_items(client, row, other, kind="tension"):
    return client.post(f"{BASE}/{row['id']}/links", json={"version": row["version"], "target_id": other["id"], "kind": kind})


def erase(client, row):
    return client.delete(f"{BASE}/{row['id']}?version={row['version']}")


def basis(text="Вымышленное свидетельство"):
    return {"kind": "manual", "text": text, "occurred_on": "2026-03-20"}


def second_owner(db, stub):
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users (username) VALUES ('portrait-other-test') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}), owner


def test_upgrade_preserves_previous_stages(test_settings, stub):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        for version in (1, 2):
            path = next(MIGRATIONS.glob(f"{version:03d}_*.sql"))
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations VALUES (%s)", (version,))
    client = TestClient(create_app(test_settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN})
    profile = client.get("/api/profile").json()
    dialog = client.post("/api/dialogs", json={"title": "Вымышленный диалог этапа 01"}).json()
    path = f"/api/dialogs/{dialog['id']}/messages"
    messages = client.post(path, json={"request_key": str(uuid4()), "content": "Тест миграции"}).json()
    job = client.post("/api/jobs", json={"request_key": str(uuid4()), "type": "demo", "text": "Вымышленное задание"}).json()
    topic = client.post("/api/interests/topics", json={"name": "Тестовая область этапа 02"}).json()
    saved = client.put(f"/api/interests/{topic['id']}/preference", json={"version": topic["version"], "status": "potential"}).json()
    migrate(db)
    migrate(db)
    assert client.get("/api/ready").json()["ready"]
    assert client.get("/api/profile").json() == profile
    assert client.get(path).json() == messages
    assert client.get(f"/api/jobs/{job['id']}").json() == job
    assert saved in client.get("/api/interests").json()
    assert client.get(BASE).json() == []


@pytest.mark.parametrize("kind", ["belief", "reasoning", "life_context", "open_question"])
def test_each_type_reads_after_restart(client, db, stub, kind):
    assert client.get(BASE).json() == []
    created = item(client, kind=kind, arguments="Аргумент А", conditions="Вымышленное условие", sources=[basis()])
    reopened = TestClient(create_app(db.settings, stub), base_url=ORIGIN)
    assert get(reopened, created) == created
    assert created["kind"] == kind and created["version"] == 1 and created["active"]
    assert created["sources"][0]["text"] == "Вымышленное свидетельство"
    assert stub.calls == []


def test_provenance_requires_basis_and_is_independent_of_review(client):
    for origin in ("observation", "hypothesis"):
        refused = client.post(BASE, json={"kind": "reasoning", "content": "Предположение", "origin": origin})
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "portrait_evidence_required"
    observed = item(client, origin="observation", sources=[basis()])
    assert observed["origin"] == "observation"
    assert review(client, observed, "confirmed").status_code == 422
    direct = item(client, content="Я высказал самостоятельное суждение")
    assert direct["origin"] == "direct_statement" and direct["sources"] == []
    hypo = item(client, origin="hypothesis", sources=[basis()])
    assert hypo["confirmation"] == "unconfirmed" and hypo["reviewed_at"] is None
    confirmed = review(client, hypo, "confirmed").json()
    assert confirmed["origin"] == "hypothesis" and confirmed["confirmation"] == "confirmed" and confirmed["reviewed_at"]
    assert review(client, confirmed, "confirmed").json()["version"] == confirmed["version"]
    rejected = review(client, confirmed, "rejected").json()
    assert not rejected["active"] and rejected["origin"] == "hypothesis"
    assert rejected["id"] not in {row["id"] for row in client.get(BASE).json()}
    assert [row["id"] for row in client.get(BASE, params={"view": "all", "confirmation": "rejected"}).json()] == [hypo["id"]]
    records = history(client, hypo)
    assert [record["action"] for record in records] == ["reviewed", "reviewed", "created"]
    assert records[0]["previous"]["confirmation"] == "confirmed" and records[0]["current"]["confirmation"] == "rejected"
    assert records[0]["actor_id"] == client.get("/api/profile").json()["id"] and records[0]["changed_at"]


def test_edits_preserve_historical_values_and_avoid_noop_revisions(client):
    row = item(client, content="Честность важна", valid_from="2024-01-02", sources=[basis("Первоначальное основание")])
    unchanged = edit(client, row, sources=[basis("Первоначальное основание")])
    assert unchanged.status_code == 200 and unchanged.json() == row
    updated = edit(client, row, content="Иногда сострадание важнее", conditions="Другая ситуация",
                   valid_from="2025-01-02", sources=[basis("Позднейшее основание")], reason="Вымышленное уточнение")
    assert updated.status_code == 200, updated.text
    changed = history(client, row)[0]
    assert changed["previous"]["content"] == "Честность важна"
    assert changed["previous"]["valid_from"] == "2024-01-02"
    assert changed["previous"]["sources"][0]["text"] == "Первоначальное основание"
    assert changed["current"]["sources"][0]["text"] == "Позднейшее основание"
    assert changed["reason"] == "Вымышленное уточнение" and changed["version"] == 2
    hypothesis = item(client, origin="hypothesis", sources=[basis()])
    accepted = review(client, hypothesis, "confirmed").json()
    assert edit(client, accepted, content="Изменённая гипотеза").json()["confirmation"] == "unconfirmed"


def test_dates_filters_and_no_rewrite_of_beliefs(client):
    belief = item(client, content="Устойчивая отдельная позиция")
    context = item(client, kind="life_context", content="ПРОБНОЕ ЗАНЯТИЕ", valid_from="1900-01-01", valid_until="1900-12-31")
    assert not context["active"]
    assert client.get(BASE, params={"view": "all", "q": "пробное", "kind": "life_context"}).json()[0]["id"] == context["id"]
    assert edit(client, context, valid_from="2026-12-31", valid_until="2026-01-01").status_code == 422
    assert edit(client, context, valid_until="2026-02-31").status_code == 422
    assert edit(client, context, valid_until=None).json()["valid_until"] is None
    assert get(client, belief) == belief


def test_links_are_visible_both_ways_and_independently_versioned(client):
    first = item(client, content="Вымышленный взгляд А")
    second = item(client, content="Вымышленный взгляд Б")
    assert connect_items(client, first, first).status_code == 422
    linked = connect_items(client, first, second)
    assert linked.status_code == 200, linked.text
    left, right = linked.json(), get(client, second)
    assert left["links"] == right["links"] and left["version"] == right["version"] == 2
    assert left["content"] != right["content"]
    assert connect_items(client, right, left).json() == right
    link_id = left["links"][0]["id"]
    removed = client.delete(f"{BASE}/{second['id']}/links/{link_id}?version=2")
    assert removed.status_code == 200 and get(client, first)["links"] == []
    assert history(client, first)[0]["action"] == "link_removed"


def test_message_source_is_explicit_owner_scoped_and_survives_no_copy(client, db, stub):
    other, _ = second_owner(db, stub)
    dialog = client.post("/api/dialogs", json={"title": "Пробный источник"}).json()
    turn = client.post(f"/api/dialogs/{dialog['id']}/messages", json={"request_key": str(uuid4()), "content": "Синтетическая реплика"}).json()
    key = turn["messages"][0]["id"]
    reference = {"kind": "message", "message_id": key}
    assert client.get(BASE).json() == []
    unauthorized = other.post(BASE, json={"kind": "belief", "content": "Проба доступа", "origin": "hypothesis", "sources": [reference]})
    assert unauthorized.status_code == 404
    linked = item(client, origin="hypothesis", sources=[reference])
    assert linked["sources"][0]["excerpt"] == "Синтетическая реплика"
    assert history(client, linked)[0]["current"]["sources"][0]["excerpt"] is None
    assert client.delete(f"/api/dialogs/{dialog['id']}").status_code == 204
    updated = get(client, linked)
    assert not updated["active"] and updated["sources"][0]["message_id"] is None
    assert history(client, linked)[0]["current"]["sources"][0]["message_id"] is None
    assert review(client, updated, "confirmed").status_code == 422
    assert len(stub.calls) == 1  # Only the explicit stage 01 request used its test adapter.


def test_shared_basis_and_removal_scrub_current_and_older_links(client, db, stub):
    other, _ = second_owner(db, stub)
    theirs = item(other, content="Вымышленное чужое убеждение")
    doomed = item(client, content="Исключительно удаляемый текст", sources=[basis("Общее вымышленное основание"), basis("Удаляемое основание")])
    source_id = doomed["sources"][0]["id"]
    keep = item(client, content="Другая позиция", sources=[{"kind": "existing", "source_id": source_id}])
    left = connect_items(client, doomed, keep).json()
    link_id = left["links"][0]["id"]
    assert client.delete(f"{BASE}/{doomed['id']}/links/{link_id}?version={left['version']}").status_code == 200
    left = connect_items(client, get(client, doomed), get(client, keep), "clarifies").json()
    assert erase(client, left).status_code == 204
    assert client.get(f"{BASE}/{doomed['id']}").status_code == 404
    assert client.get(f"{BASE}/{doomed['id']}/history").status_code == 404
    assert get(client, keep)["links"] == []
    assert get(client, keep)["sources"][0]["id"] == source_id
    assert history(client, keep)[0]["action"] == "related_deleted"
    exported = client.get(f"{BASE}/export")
    assert doomed["id"] not in exported.text and "Исключительно удаляемый текст" not in exported.text
    assert "Удаляемое основание" not in exported.text and link_id not in exported.text
    assert theirs["id"] not in exported.text and get(other, theirs) == theirs
    assert erase(client, get(client, keep)).status_code == 204
    with db.connect() as conn:
        assert conn.execute("SELECT 1 FROM portrait_sources WHERE id = %s", (source_id,)).fetchone() is None


def test_owner_isolation_topic_selection_and_export(client, db, stub):
    other, owner = second_owner(db, stub)
    foreign_topic = other.post("/api/interests/topics", json={"name": "Чужая вымышленная тема"}).json()
    assert client.post(BASE, json={"kind": "belief", "origin": "direct_statement", "content": "Новый элемент", "topic_id": foreign_topic["id"]}).status_code == 404
    catalog = next(row for row in client.get("/api/interests").json() if row["source"] == "catalog")
    rating = client.put(f"/api/interests/{catalog['id']}/preference", json={"version": catalog["version"], "status": "sustained", "motives": ["критическое изучение"]})
    assert rating.status_code == 200 and client.get(BASE).json() == []
    mine = item(client, topic_id=catalog["id"], sources=[basis()])
    theirs = item(other, sources=[basis("Только другой владелец")])
    assert client.get(f"{BASE}/{theirs['id']}").status_code == 404
    assert client.get(f"{BASE}/{theirs['id']}/history").status_code == 404
    assert edit(client, theirs, content="Подмена").status_code == 404 and erase(client, theirs).status_code == 404
    assert review(client, theirs, "confirmed").status_code == 404
    assert connect_items(client, mine, theirs).status_code == 404
    assert client.delete(f"{BASE}/{theirs['id']}/links/{uuid4()}?version=1").status_code == 404
    assert client.post(BASE, json={"kind": "belief", "origin": "direct_statement", "content": "Подмена", "owner_id": str(owner)}).status_code == 422
    assert client.post(BASE, json={"kind": "belief", "origin": "hypothesis", "content": "Подмена", "sources": [{"kind": "existing", "source_id": theirs['sources'][0]['id']}]}).status_code == 404
    exported = client.get(f"{BASE}/export")
    result = exported.json()
    assert exported.status_code == 200 and exported.headers["Content-Disposition"] == 'attachment; filename="portrait.json"'
    assert result["format_version"] == 1 and result["exported_at"]
    assert [row["id"] for row in result["items"]] == [mine["id"]]
    assert result["items"][0]["history"][0]["version"] == 1
    assert result["items"][0]["sources"][0]["text"] == "Вымышленное свидетельство"
    assert "Только другой владелец" not in exported.text
    assert stub.calls == []


def test_concurrent_edits_conflict(client):
    row = item(client)
    ready = Barrier(2, timeout=5)

    def save(text):
        ready.wait()
        return edit(client, row, content=text)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(save, text) for text in ("Редакция А", "Редакция Б")]
        responses = [task.result(timeout=8) for task in tasks]
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert next(response for response in responses if response.status_code == 409).json()["error"]["current_version"] == 2
    assert erase(client, row).status_code == 409
    assert [record["version"] for record in history(client, row)] == [2, 1]
