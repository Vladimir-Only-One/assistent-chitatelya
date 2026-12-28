from uuid import uuid4

import pytest

from app.full_reading_transport import request
from app.reading_contracts import EssayDraft
from app.reading_verify import NOTE_PROVENANCE, SourceValidationError, SourceVerifier


def fixture():
    chunk, portrait = str(uuid4()), str(uuid4())
    note = {"paragraph": 0, "kind": "personal", "text": "Ремарка.", "chunk_id": chunk,
            "quote": "Точная цитата.", "translation": None, "context_id": portrait,
            "context_version": 2, "provenance": "portrait"}
    draft = {"paragraphs": [{"text": "слово " * 300, "sources": [chunk]}], "notes": [note], "limitations": []}
    material = {"chunks": [{"id": chunk, "content": "Точная цитата. Другой текст."}],
                "context": [{"id": portrait, "version": 2}], "settings": {"pages": "1-2"}, "source_words": 500}
    return draft, material


@pytest.mark.parametrize(("changes", "reason"), [
    ({"quote": "Чужая цитата."}, "quote"),
    ({"translation": "Перевод", "quote": None}, "quote"),
    ({"provenance": "book"}, "provenance"),
    ({"context_id": None}, "portrait_link"),
    ({"context_id": str(uuid4())}, "portrait_link"),
    ({"context_version": None}, "portrait_version"),
    ({"context_version": 3}, "portrait_version"),
    ({"paragraph": 1}, "paragraph"),
    ({"chunk_id": None, "quote": None}, "source_required"),
    ({"chunk_id": str(uuid4())}, "source_id"),
    ({"kind": "meaning", "provenance": "book"}, "portrait_link"),
])
def test_source_reasons(changes, reason):
    draft, material = fixture()
    draft["notes"][0].update(changes)
    with pytest.raises(SourceValidationError) as error:
        SourceVerifier().verify(EssayDraft.model_validate(draft), material)
    assert error.value.details["validation_reason"] == reason


@pytest.mark.parametrize("words", [10, 551])
def test_length_reason(words):
    draft, material = fixture()
    draft["paragraphs"][0]["text"] = "раз " * words
    with pytest.raises(SourceValidationError) as error:
        SourceVerifier().verify(EssayDraft.model_validate(draft), material)
    assert error.value.code == "reading_length"
    assert error.value.details["validation_reason"] == "length"


def test_schema_matches_verifier_note_rules():
    draft, material = fixture()
    assert SourceVerifier().verify(EssayDraft.model_validate(draft), material)["words"] == 300
    chunk, portrait = material["chunks"][0]["id"], material["context"][0]["id"]
    inp = {"sources": [{"id": chunk, "text": "Точная цитата."}],
           "context": [{"id": portrait, "version": 2}]}
    schema = request("essay", inp)["format"]["schema"]
    defs = schema["$defs"]
    variants = [defs[r["$ref"].split("/")[-1]] for r in schema["properties"]["notes"]["items"]["anyOf"]]
    assert len(variants) == len(NOTE_PROVENANCE)
    for variant in variants:
        p = variant["properties"]
        kind = p["kind"]["enum"][0]
        assert p["provenance"]["enum"] == [NOTE_PROVENANCE[kind]]
        assert set(variant["required"]) == set(p) and variant["additionalProperties"] is False
        if kind == "personal":
            assert p["context_id"]["enum"] == [portrait] and p["context_version"]["enum"] == [2]
        else:
            assert p["context_id"] == p["context_version"] == {"type": "null"}
        if kind != "external":
            assert p["chunk_id"] == {"$ref": "#/$defs/AllowedChunk"}
    inp["context"] = []
    assert "Note_personal_0" not in request("essay", inp)["format"]["schema"]["$defs"]


def test_received_rejection_is_not_a_network_unknown(client, db, monkeypatch):
    from app import full_reading as full, jobs, reading
    from app.errors import Problem
    from app.full_reading_transport import FixtureTransport
    from test_full_reading import setup, preview, launch

    path, _, _ = setup(client, db)
    monkeypatch.setattr(full, "live_approval", lambda *args: True)
    plan = preview(client, path)
    response = launch(client, path, plan, "live")
    assert response.status_code == 202, (response.text, plan["snapshot"]["blockers"])
    class Rejected(FixtureTransport):
        def call(self, kind, payload, **kw):
            output = super().call(kind, payload, **kw)
            if kind == "essay":
                output["notes"][0]["provenance"] = "portrait"
            return output
    claim = jobs.claim_job(db)
    with pytest.raises(Problem, match="reading_invalid"):
        full.process(db, claim, Rejected())
    reading.fail(db, claim, "reading_invalid")
    detail = client.get(path + "/full-readings/" + plan["id"]).json()
    assert detail["state"] == "failed"
    assert detail["progress"][-1]["validation_error"] == "provenance"
    assert detail["uncertain"] == 0

    another = preview(client, path)
    assert launch(client, path, another, "live").status_code == 202
    class NetworkUnknown:
        def call(self, *args, **kwargs):
            raise Problem("ai_usage_unknown")
    claim = jobs.claim_job(db)
    with pytest.raises(Problem, match="ai_usage_unknown"):
        full.process(db, claim, NetworkUnknown())
    reading.fail(db, claim, "ai_usage_unknown")
    detail = client.get(path + "/full-readings/" + another["id"]).json()
    assert detail["state"] == "unknown" and detail["uncertain"] == 1
