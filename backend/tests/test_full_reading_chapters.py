from uuid import uuid4, UUID

import pytest

from app import full_reading as full, jobs
from app.errors import Problem
from app.full_reading_transport import FixtureTransport
from test_full_reading import setup, preview, launch


def test_inclusive_range_excludes_other_chapters_and_revalidates(client, db):
    path, book, owner = setup(client, db)
    catalog = client.get(path + "/full-readings/chapters").json()
    assert len(catalog) == 2
    first, last = catalog
    with db.connect() as conn:
        conn.execute("UPDATE book_sections SET content=%s WHERE id=%s", ("Выбранный маяк. " * 40, first["id"]))
        conn.execute("UPDATE book_sections SET content=%s WHERE id=%s", ("ИСКЛЮЧЁННАЯ ГЛАВА.", last["id"]))
    scope = {"start_id": first["id"], "end_id": first["id"]}
    plan = preview(client, path, chapter_range=scope)
    assert plan["snapshot"]["chapter_range"]["end_id"] == first["id"]
    assert {p["section"] for p in plan["snapshot"]["parts"]} == {first["id"]}
    assert plan["snapshot"]["planned_requests"] == len(plan["snapshot"]["steps"])
    assert launch(client, path, plan).status_code == 202
    class Capture(FixtureTransport):
        def call(self, kind, payload, **kw):
            assert "ИСКЛЮЧЁННАЯ ГЛАВА" not in full.canonical(payload)
            return super().call(kind, payload, **kw)
    full.process(db, jobs.claim_job(db), Capture())
    assert client.get(path + "/full-readings/" + plan["id"]).json()["state"] == "ready"
    pending = preview(client, path, chapter_range=scope)
    with db.connect() as conn:
        conn.execute("UPDATE book_sections SET content=%s WHERE id=%s", ("Изменённый текст.", first["id"]))
    assert launch(client, path, pending).status_code == 409


def test_range_rejects_reversed_unknown_and_other_owner(client, db):
    path, book, owner = setup(client, db)
    catalog = client.get(path + "/full-readings/chapters").json()
    first, last = catalog
    for start, end in [(last["id"], first["id"]), (first["id"], str(uuid4()))]:
        r = client.post(path + "/full-readings/preview", json={
            "goal": "Выбор", "chapter_range": {"start_id": start, "end_id": end}})
        assert r.status_code == 422
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
        with pytest.raises(Problem, match="not_found"):
            full.source_plan(conn, other, book, {"start_id": first["id"], "end_id": last["id"]})
