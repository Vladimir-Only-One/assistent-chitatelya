from uuid import uuid4, UUID

import pytest

from app import full_reading as full, jobs, reading
from app.errors import Problem
from app.full_reading_transport import FixtureTransport, request
from app.reading_contracts import EssayDraft
from test_full_reading import setup, preview, launch


def test_essay_schema_and_validation_reject_unoffered_source():
    allowed, other, context = map(str, (uuid4(), uuid4(), uuid4()))
    inp = {"sources": [{"id": allowed, "text": "Точная цитата."}], "context": [{"id": context, "version": 2}]}
    schema = request("essay", inp)["format"]["schema"]["$defs"]
    assert schema["Paragraph"]["properties"]["sources"]["items"]["enum"] == [allowed]
    assert schema["AllowedChunk"]["enum"] == [allowed]
    personal = schema["Note_personal_0"]["properties"]
    assert personal["chunk_id"]["$ref"] == "#/$defs/AllowedChunk"
    assert personal["context_id"]["enum"] == [context]
    assert personal["context_version"]["enum"] == [2]
    draft = EssayDraft.model_validate({"paragraphs": [{"text": "Вывод.", "sources": [other]}],
                                      "notes": [], "limitations": []})
    with pytest.raises(full.InvalidReadingOutput, match="reading_invalid") as error:
        full.validate_essay_sources(draft, inp)
    assert error.value.details["validation_reason"] == "source_id"
    note = {"paragraph": 0, "kind": "meaning", "text": "Ремарка.", "chunk_id": other,
            "quote": None, "translation": None, "context_id": None, "context_version": None,
            "provenance": "book"}
    draft = EssayDraft.model_validate({"paragraphs": [{"text": "Вывод.", "sources": [allowed]}],
                                      "notes": [note], "limitations": []})
    with pytest.raises(full.InvalidReadingOutput) as error:
        full.validate_essay_sources(draft, inp)
    assert error.value.details["validation_reason"] == "source_id"
    note.update(chunk_id=allowed, quote="Другая цитата.")
    draft = EssayDraft.model_validate({"paragraphs": [{"text": "Вывод.", "sources": [allowed]}],
                                      "notes": [note], "limitations": []})
    with pytest.raises(full.InvalidReadingOutput) as error:
        full.validate_essay_sources(draft, inp)
    assert error.value.details["validation_reason"] == "quote"


def test_prepare_only_final_from_failed_history(client, db, monkeypatch):
    path, book, owner = setup(client, db)
    class BadFinal(FixtureTransport):
        def call(self, kind, payload, **kw):
            output = super().call(kind, payload, **kw)
            if kind == "essay":
                output["paragraphs"][0]["sources"] = [str(uuid4())]
            return output
    with monkeypatch.context() as patch:
        patch.setattr(full, "VERSION", "full-reading-4")
        original = preview(client, path)
        assert launch(client, path, original).status_code == 202
        claim = jobs.claim_job(db)
        with pytest.raises(Problem, match="reading_invalid"):
            full.process(db, claim, BadFinal())
        reading.fail(db, claim, "reading_invalid")
    with db.connect() as conn:
        before = conn.execute("SELECT position,state,result FROM full_reading_steps WHERE plan_id=%s ORDER BY position",
                              (original["id"],)).fetchall()
        usage_before = conn.execute("SELECT * FROM ai_usage ORDER BY id").fetchall()
    assert before[-1]["result"]["validation_error"] == "source_id"
    response = client.post(path + "/full-readings/" + original["id"] + "/prepare-final")
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["snapshot"]["planned_requests"] == 1
    assert plan["snapshot"]["reused_steps"] == len(before) - 1
    assert plan["snapshot"]["reuse"]["plan_id"] == original["id"]
    longer = client.post(path + "/full-readings/" + original["id"] + "/prepare-final", json={"pages": "6-8"})
    assert longer.status_code == 200, longer.text
    longer_plan = longer.json()
    assert longer_plan["snapshot"]["pages"] == "6-8"
    assert longer_plan["snapshot"]["planned_requests"] == 1
    assert longer_plan["snapshot"]["reuse"] == plan["snapshot"]["reuse"]
    assert plan["snapshot"]["pages"] == original["snapshot"]["pages"]
    instructions = request("essay", {"sources": [{"id": str(uuid4())}], "pages": "6-8"})["instructions"]
    assert "1650 до 2200 слов" in instructions
    plan = longer_plan
    assert plan["id"] in [p["id"] for p in client.get(path + "/full-readings").json()]
    assert launch(client, path, plan, "live").status_code == 503
    launched = launch(client, path, plan)
    assert launched.status_code == 202, launched.text
    class CountFinal(FixtureTransport):
        calls = []
        def call(self, kind, payload, **kw):
            self.calls.append(kind)
            return super().call(kind, payload, **kw)
    transport = CountFinal()
    full.process(db, jobs.claim_job(db), transport)
    assert transport.calls == ["essay"]
    with db.connect() as conn:
        after = conn.execute("SELECT position,state,result FROM full_reading_steps WHERE plan_id=%s ORDER BY position",
                             (original["id"],)).fetchall()
        assert after == before
        assert conn.execute("SELECT * FROM ai_usage ORDER BY id").fetchall() == usage_before
        other = conn.execute("INSERT INTO users(username) VALUES (%s) RETURNING id", (str(uuid4()),)).fetchone()["id"]
        with pytest.raises(Problem, match="not_found"):
            full.reuse_source(conn, other, book, UUID(original["id"]))
    detail = client.get(path + "/full-readings/" + plan["id"]).json()
    assert detail["state"] == "ready"
    essay = client.get(path + "/readings/" + launched.json()["essay_id"]).json()
    assert essay["result"]["range"] == [1650, 2200]
    assert 1650 <= essay["result"]["words"] <= 2200
    assert client.post(path + "/full-readings/" + original["id"] + "/revoke").status_code == 200
    assert client.get(path + "/full-readings/" + plan["id"]).status_code == 404
