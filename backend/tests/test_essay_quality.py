import json
from uuid import uuid4

import pytest

from app import essay_pilot, essay_quality as review
from app.errors import Problem


@pytest.fixture
def pilot_files(db, tmp_path, monkeypatch):
    plan = essay_pilot.prepare()
    monkeypatch.setattr(review, "MANIFEST", plan["manifest_sha256"])
    root = tmp_path / "pilot"
    root.mkdir()
    def write(name, data):
        (root / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write("plan.json", plan)
    ledger, results = [], []
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
        for request in plan["manifest"]["requests"]:
            mode = request["mode"]
            uid = str(uuid4())
            usage = {"id": uid, "status": "succeeded", "model": essay_pilot.MODEL,
                     "policy_version": essay_pilot.PILOT_ID, "price_version": "test-price",
                     "input_tokens": 100, "output_tokens": 50, "cached_tokens": 0,
                     "reserved_usd": "0.01", "accounted_usd": "0.001"}
            conn.execute("""INSERT INTO ai_usage (id,pilot_id,operation,model,policy_version,price_version,
                payload_hash,status,reserved_usd,accounted_usd,input_tokens,output_tokens,cached_tokens)
                VALUES (%s,%s,'reading_pilot',%s,%s,%s,%s,'succeeded',0.01,0.001,100,50,0)""",
                (uid, essay_pilot.PILOT_ID, essay_pilot.MODEL, essay_pilot.PILOT_ID, "test-price", request["sha256"]))
            paragraphs = [{"text": t, "sources": [cid]} for t, cid in zip(essay_pilot.TEXTS, essay_pilot.CHUNK_IDS)]
            notes = [{"paragraph": 0, "kind": k, "text": "Вымышленная ремарка.",
                      "chunk_id": essay_pilot.CHUNK_IDS[0], "quote": None, "translation": None,
                      "context_id": None, "context_version": None, "provenance": p}
                     for k, p in (("meaning", "book"), ("interpretation", "interpretation"), ("question", "reflection"))]
            if mode == "moderate":
                notes.append({"paragraph": 0, "kind": "personal", "text": "Возможный акцент.",
                              "chunk_id": None, "quote": None, "translation": None,
                              "context_id": essay_pilot.CONTEXT["id"], "context_version": 1, "provenance": "portrait"})
            answer = json.dumps({"paragraphs": paragraphs, "notes": notes, "limitations": ["Мотивы неизвестны."]},
                                ensure_ascii=False)
            write(mode + ".json", {"mode": mode, "sha256": request["sha256"], "model": essay_pilot.MODEL,
                                  "answer": answer, "input_tokens": 100, "output_tokens": 50,
                                  "total_tokens": 150, "usage": usage})
            ledger.append({"id": uid, "payload_hash": request["sha256"], **{
                k: usage[k] for k in ("status", "input_tokens", "output_tokens", "cached_tokens",
                                      "reserved_usd", "accounted_usd")}})
            if mode == "neutral":
                results.append({"mode": mode, "sha256": request["sha256"], "usage": usage})
    write("result.json", {"manifest_sha256": plan["manifest_sha256"], "status": "stopped",
                          "error_code": "reading_invalid", "results": results, "ledger": ledger})
    return root, owner


def test_import_review_export_delete(client, db, pilot_files):
    root, owner = pilot_files
    response = client.post("/api/essay-quality/import", json={"source": str(root)})
    assert response.status_code == 200 and response.json()["created"]
    identity = response.json()["id"]
    assert client.post("/api/essay-quality/import", json={"source": str(root)}).json() == {"id": identity, "created": False}
    path = "/api/essay-quality/" + identity
    row = client.get(path).json()
    assert row["metadata"]["modes"]["neutral"]["automatic"]["passed"]
    assert row["metadata"]["modes"]["moderate"]["automatic"]["missing_sources"][0]["kind"] == "personal"
    assert not row["metadata"]["modes"]["moderate"]["automatic"]["passed"]
    fields = {"version": row["version"], "neutral": {"usefulness": 2, "coherence": 2},
              "moderate": {"usefulness": 2, "references": "issues"},
              "decision": "accept_research", "differences": "Акцент на риске."}
    saved = client.put(path + "/evaluation", json=fields)
    assert saved.status_code == 200
    assert not saved.json()["metadata"]["modes"]["moderate"]["automatic"]["passed"]
    assert client.put(path + "/evaluation", json=fields).status_code == 409
    fields["version"] = saved.json()["version"]
    fields["decision"] = "revise"
    updated = client.put(path + "/evaluation", json=fields).json()
    assert client.get(path + "/export").json()["evaluation"]["decision"] == "revise"
    assert client.delete(path + f'?version={updated["version"]}').status_code == 422
    assert client.delete(path + f'?version={updated["version"]}&confirmed=true').status_code == 204
    assert client.get(path).status_code == 404
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM ai_usage WHERE pilot_id=%s",
                            (essay_pilot.PILOT_ID,)).fetchone()["n"] == 2
    assert client.post("/api/essay-quality/import", json={"source": str(root)}).status_code == 409


@pytest.mark.parametrize("file", review.FILES)
def test_missing_files(pilot_files, file):
    root, _ = pilot_files
    (root / file).unlink()
    with pytest.raises(Problem) as e:
        review.read_pair(root)
    assert e.value.code == "essay_import_missing" and e.value.details["files"] == [file]


def test_hash_and_ledger_mismatch(db, pilot_files):
    root, owner = pilot_files
    path = root / "moderate.json"
    answer = json.loads(path.read_text(encoding="utf-8"))
    answer["sha256"] = "0" * 64
    path.write_text(json.dumps(answer), encoding="utf-8")
    with pytest.raises(Problem, match="essay_import_invalid"):
        review.import_pair(db, owner, root)
    answer["sha256"] = json.loads((root / "plan.json").read_text(encoding="utf-8"))["manifest"]["requests"][1]["sha256"]
    path.write_text(json.dumps(answer), encoding="utf-8")
    with db.connect() as conn:
        conn.execute("UPDATE ai_usage SET input_tokens=101 WHERE id=%s", (answer["usage"]["id"],))
    with pytest.raises(Problem, match="essay_import_invalid"):
        review.import_pair(db, owner, root)


def test_owner_isolation(db, pilot_files):
    root, owner = pilot_files
    identity, _ = review.import_pair(db, owner, root)
    other = uuid4()
    with db.connect() as conn:
        conn.execute("INSERT INTO users (id, username) VALUES (%s, 'other-review-test')", (other,))
        with pytest.raises(Problem, match="not_found"):
            review.get_row(conn, other, identity)
    with pytest.raises(Problem, match="not_found"):
        review.import_pair(db, other, root)
