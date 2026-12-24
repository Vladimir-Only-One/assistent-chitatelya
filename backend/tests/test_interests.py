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
BASE = "/api/interests"


def get_map(client):
    response = client.get(BASE)
    assert response.status_code == 200, response.text
    return response.json()


def catalog(client, name="Философия"):
    return next(row for row in get_map(client) if row["name"] == name and row["source"] == "catalog")


def add(client, name, parent=None):
    response = client.post(f"{BASE}/topics", json={"name": name, "parent_id": parent and parent["id"]})
    assert response.status_code == 201, response.text
    return response.json()


def preference(client, topic, status="sustained", motives=None, note=None):
    return client.put(f"{BASE}/{topic['id']}/preference", json={
        "version": topic["version"], "status": status, "motives": motives or [], "note": note,
    })


def changes(client, topic):
    response = client.get(f"{BASE}/{topic['id']}/history")
    assert response.status_code == 200, response.text
    return response.json()


def other_client(db, stub):
    with db.connect() as conn:
        owner = conn.execute("INSERT INTO users (username) VALUES ('interests-other-test') RETURNING id").fetchone()["id"]
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {"id": owner}
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}), owner


def test_clean_catalog_is_idempotent_and_unrated(client, db, stub):
    before = get_map(client)
    assert len(before) == 12
    assert len({row["id"] for row in before}) == 12
    assert all(row["source"] == "catalog" and row["preference"] is None and row["version"] == 0 for row in before)
    assert all("owner_id" not in row for row in before)
    assert changes(client, catalog(client)) == []
    migrate(db)
    assert get_map(client) == before
    assert stub.calls == []


def test_upgrade_preserves_foundation_dialog(test_settings, stub):
    db = Database(test_settings)
    with db.connect() as conn:
        conn.execute((MIGRATIONS / "001_foundation.sql").read_text(encoding="utf-8"))
        conn.execute("CREATE TABLE schema_migrations (version integer PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations VALUES (1)")
    client = TestClient(create_app(test_settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN})
    profile = client.get("/api/profile").json()
    dialog = client.post("/api/dialogs", json={"title": "Диалог из этапа 01"}).json()
    path = f"/api/dialogs/{dialog['id']}/messages"
    history = client.post(path, json={"content": "Вымышленный тест миграции", "request_key": str(uuid4())})
    assert history.status_code == 200, history.text
    migrate(db)
    migrate(db)
    assert client.get("/api/profile").json() == profile
    assert client.get(path).json() == history.json()
    assert client.get("/api/ready").json()["ready"]
    assert len(get_map(client)) == 12


@pytest.mark.parametrize("status", ["unexplored", "sustained", "situational", "potential", "not_interested", "do_not_discuss"])
def test_status_motives_and_note_survive_new_app(client, db, stub, status):
    topic = add(client, "Ницше", catalog(client))
    response = preference(client, topic, status, ["  критическое изучение  ", "Свободный мотив"], " Пробная заметка \n вторая строка  ")
    assert response.status_code == 200, response.text
    saved = response.json()
    reopened = TestClient(create_app(db.settings, stub), base_url=ORIGIN)
    assert next(row for row in get_map(reopened) if row["id"] == topic["id"]) == saved
    assert saved["preference"]["status"] == status
    assert saved["preference"]["motives"] == ["критическое изучение", "Свободный мотив"]
    assert saved["preference"]["note"] == "Пробная заметка \n вторая строка"
    assert stub.calls == []


def test_unicode_duplicate_scope_hierarchy_and_invalid_names(client):
    parent = catalog(client)
    middle = add(client, "  Этика  ", parent)
    child = add(client, "Незнакомая дилемма", middle)
    assert middle["name"] == "Этика" and child["parent_id"] == middle["id"]
    assert client.post(f"{BASE}/topics", json={"name": " \t "}).status_code == 422
    assert client.post(f"{BASE}/topics", json={"name": "я" * 121}).status_code == 422
    assert client.post(f"{BASE}/topics", json={"name": "ошибка\u0000"}).status_code == 422
    assert client.post(f"{BASE}/topics", json={"name": "ФИЛОСОФИЯ"}).json()["error"]["topic_id"] == parent["id"]
    duplicate = client.post(f"{BASE}/topics", json={"name": "НЕЗНАКОМАЯ\t  ДИЛЕММА", "parent_id": middle["id"]})
    assert duplicate.status_code == 409 and duplicate.json()["error"]["topic_id"] == child["id"]
    assert add(client, child["name"])["parent_id"] is None
    for bad_parent in (middle, child):
        cycle = client.patch(f"{BASE}/topics/{middle['id']}", json={"parent_id": bad_parent["id"], "version": middle["version"]})
        assert cycle.status_code == 422 and cycle.json()["error"]["code"] == "interest_cycle"
    assert client.patch(f"{BASE}/topics/{parent['id']}", json={"name": "Новая философия", "version": 0}).status_code == 403
    assert client.delete(f"{BASE}/topics/{parent['id']}?version=0").status_code == 403
    altered = client.patch(f"{BASE}/topics/{child['id']}", json={"name": "Новая дилемма", "parent_id": parent["id"], "version": child["version"]})
    assert altered.status_code == 200, altered.text
    assert client.patch(f"{BASE}/topics/{child['id']}", json={"name": "Устаревший черновик", "version": child["version"]}).status_code == 409
    latest = changes(client, child)[0]
    assert latest["previous"]["parent_name"] == middle["name"]
    assert latest["current"]["parent_id"] == parent["id"]
    assert latest["current"]["name"] == "Новая дилемма"


def test_reset_preserves_history_and_neutral_noop(client):
    topic = catalog(client)
    first = preference(client, topic, "unexplored").json()
    assert first["preference"] is None and first["version"] == 0
    saved = preference(client, first, "not_interested", ["Вымышленная причина"], "Заметка").json()
    saved = preference(client, saved, "do_not_discuss").json()
    reset = client.delete(f"{BASE}/{topic['id']}/preference?version={saved['version']}")
    assert reset.status_code == 200, reset.text
    assert reset.json()["preference"] is None
    rows = changes(client, topic)
    assert [row["kind"] for row in rows] == ["preference_reset", "preference_saved", "preference_saved"]
    assert [row["version"] for row in rows] == [3, 2, 1] and all(row["changed_at"] for row in rows)
    assert rows[0]["previous"]["status"] == "do_not_discuss" and rows[0]["current"] is None
    assert rows[1]["previous"]["motives"] == ["Вымышленная причина"]
    assert preference(client, topic, "potential").json()["error"]["code"] == "interest_version_conflict"
    assert catalog(client)["version"] == 3


def test_personal_deletion_clears_own_history_and_redacts_parent(client, db):
    topic = add(client, "Удаляемый вымышленный родитель")
    child = add(client, "Уточнение", topic)
    stale_version = topic["version"]
    topic = preference(client, topic, note="Удаляемая вымышленная заметка").json()
    stale_delete = client.delete(f"{BASE}/topics/{topic['id']}?version={stale_version}")
    assert stale_delete.json()["error"]["code"] == "interest_version_conflict"
    path = f"{BASE}/topics/{topic['id']}?version={topic['version']}"
    assert client.delete(path).json()["error"]["code"] == "interest_has_children"
    assert client.patch(f"{BASE}/topics/{child['id']}", json={"parent_id": None, "version": child["version"]}).status_code == 200
    assert client.delete(path).status_code == 204
    assert client.get(f"{BASE}/{topic['id']}/history").status_code == 404
    assert all(row["id"] != topic["id"] for row in get_map(client))
    redacted = [value for row in changes(client, child) for value in (row["previous"], row["current"])
                if value and value["parent_removed"]]
    assert len(redacted) == 2
    assert all(value["parent_name"] is None and value["parent_id"] is None for value in redacted)
    with db.connect() as conn:
        assert conn.execute("SELECT 1 FROM interest_preferences WHERE topic_id = %s", (topic["id"],)).fetchone() is None
        assert conn.execute("SELECT 1 FROM interest_history WHERE topic_id = %s", (topic["id"],)).fetchone() is None


def test_two_owners_isolate_personal_topics_and_catalog_preferences(client, db, stub):
    theirs, other_id = other_client(db, stub)
    mine = add(client, "Общее по названию")
    private = add(theirs, "Общее по названию")
    assert mine["id"] != private["id"]
    assert private["id"] not in {row["id"] for row in get_map(client)}
    assert mine["id"] not in {row["id"] for row in get_map(theirs)}
    assert preference(theirs, private, note="Чужая вымышленная заметка").status_code == 200
    assert preference(client, private).status_code == 404
    assert client.delete(f"{BASE}/{private['id']}/preference?version=1").status_code == 404
    assert client.get(f"{BASE}/{private['id']}/history").status_code == 404
    assert client.patch(f"{BASE}/topics/{private['id']}", json={"name": "Подмена", "version": 1}).status_code == 404
    assert client.delete(f"{BASE}/topics/{private['id']}?version=1").status_code == 404
    assert client.post(f"{BASE}/topics", json={"name": "Новый ребёнок", "parent_id": private['id']}).status_code == 404
    assert client.patch(f"{BASE}/topics/{mine['id']}", json={"parent_id": private['id'], "version": 1}).status_code == 404
    assert client.post(f"{BASE}/topics", json={"name": "Подмена", "owner_id": str(other_id)}).status_code == 422
    a, b = catalog(client), catalog(theirs)
    assert preference(client, a, "sustained", ["профессия"]).status_code == 200
    assert catalog(theirs)["preference"] is None and not changes(theirs, b)
    assert preference(theirs, b, "do_not_discuss").status_code == 200
    assert client.delete(f"{BASE}/{a['id']}/preference?version=1").status_code == 200
    assert catalog(theirs)["preference"]["status"] == "do_not_discuss"


def test_parallel_stale_writes_are_rejected(client):
    topic = catalog(client)
    ready = Barrier(2, timeout=5)

    def save(status):
        ready.wait()
        return preference(client, topic, status)

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(save, status) for status in ("sustained", "situational")]
        responses = [job.result(timeout=8) for job in jobs]
    assert sorted(response.status_code for response in responses) == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert loser.json()["error"]["current_version"] == 1
    assert len(changes(client, topic)) == 1
