import copy
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import quality_comparison as quality, quality_pilot
from app.dependencies import owner_id
from app.errors import Problem
from app.main import create_app
from conftest import ORIGIN


@pytest.fixture
def source(db, tmp_path):
    root = tmp_path / "pilot"
    root.mkdir()
    plan = quality_pilot.prepare()
    results = []
    with db.connect() as conn:
        owner = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()["id"]
        for request in plan["manifest"]["requests"]:
            identity = uuid4()
            usage = {"id": str(identity), "status": "succeeded", "model": quality_pilot.MODEL,
                "policy_version": "quality-11-2-v1", "price_version": "2026-12-26.1",
                "input_tokens": 30, "output_tokens": 20, "cached_tokens": 0,
                "reserved_usd": request["reserve_usd"], "accounted_usd": "0.000017500000"}
            conn.execute("""INSERT INTO ai_usage (id,pilot_id,operation,model,policy_version,price_version,payload_hash,
                status,input_tokens,output_tokens,cached_tokens,reserved_usd,accounted_usd)
                VALUES (%s,%s,'technical',%s,%s,%s,%s,'succeeded',30,20,0,%s,%s)""",
                (identity, quality_pilot.PILOT_ID, quality_pilot.MODEL, usage["policy_version"], usage["price_version"],
                 request["sha256"], usage["reserved_usd"], usage["accounted_usd"]))
            record = {"mode": request["mode"], "sha256": request["sha256"], "usage": usage}
            results.append(record)
            answer = dict(record, model=quality_pilot.MODEL, input_tokens=30, output_tokens=20, total_tokens=50,
                          answer="Вымышленный ответ F1–F4.")
            (root / (request["mode"] + ".json")).write_text(json.dumps(answer), encoding="utf-8")
    (root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (root / "result.json").write_text(json.dumps({"manifest_sha256": plan["manifest_sha256"],
        "status": "succeeded", "results": results}), encoding="utf-8")
    return root, owner


def mutate(path, fn):
    data = json.loads(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("change", ["missing", "plan", "hash", "id", "tokens", "cost", "version", "result"])
def test_invalid_import_is_atomic(db, source, change):
    root, owner = source
    if change == "missing":
        (root / "moderate.json").unlink()
    elif change == "plan":
        mutate(root / "plan.json", lambda d: d["manifest"].update(model="other"))
    elif change == "hash":
        mutate(root / "neutral.json", lambda d: d.update(sha256="0" * 64))
    elif change == "id":
        # Change both copies so validation reaches the ledger.
        bad = str(uuid4())
        mutate(root / "neutral.json", lambda d: d["usage"].update(id=bad))
        mutate(root / "result.json", lambda d: d["results"][0]["usage"].update(id=bad))
    elif change in ("tokens", "cost", "version"):
        field, value = {"tokens": ("input_tokens", 99), "cost": ("accounted_usd", "1"),
                        "version": ("price_version", "other")}[change]
        mutate(root / "neutral.json", lambda d: d["usage"].update({field: value}))
        mutate(root / "result.json", lambda d: d["results"][0]["usage"].update({field: value}))
        if change == "tokens":
            mutate(root / "neutral.json", lambda d: d.update(input_tokens=99, total_tokens=119))
    else:
        mutate(root / "result.json", lambda d: d.update(status="stopped"))
    with pytest.raises(Problem, match="quality_import"):
        quality.import_pair(db, owner, root)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM quality_comparisons").fetchone()["n"] == 0


def test_owner_idempotency_deletion_and_ledger_unchanged(db, source):
    root, owner = source
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('other') RETURNING id").fetchone()["id"]
    with pytest.raises(Problem, match="not_found"):
        quality.import_pair(db, other, root)
    identity, created = quality.import_pair(db, owner, root)
    assert created and quality.import_pair(db, owner, root) == (identity, False)
    with db.connect() as conn:
        with pytest.raises(Problem, match="not_found"):
            quality.get_row(conn, other, identity)
    # Changed response text cannot overwrite an imported pair.
    mutate(root / "neutral.json", lambda d: d.update(answer="Другой вымышленный ответ"))
    with pytest.raises(Problem, match="quality_conflict"):
        quality.import_pair(db, owner, root)
    quality.delete(db, owner, identity, 1)
    with pytest.raises(Problem, match="quality_conflict"):
        quality.import_pair(db, owner, root)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM ai_usage").fetchone()["n"] == 2
        row = conn.execute("SELECT neutral_answer, evaluation, deleted_at FROM quality_comparisons").fetchone()
        assert row["neutral_answer"] is None and row["evaluation"] is None and row["deleted_at"]


def rating():
    return {"usefulness": 2, "coherence": 0, "facts": True, "references": True, "quotes": True,
            "interpretations": True, "context": False, "explanation": "Проверено по F1."}


def test_api_evaluation_validation_export_and_isolation(client, db, source):
    root, owner = source
    identity, _ = quality.import_pair(db, owner, root)
    url = f"/api/quality-comparisons/{identity}"
    assert len(client.get("/api/quality-comparisons").json()) == 1
    initial = client.get(url).json()
    assert initial["evaluation"] is None and not initial["metadata"]["response_authenticated"]
    fields = {"version": 1, "neutral": rating(), "moderate": rating(), "decision": "review", "notes": "Проверить"}
    for bad in (-1, 3, True, "2"):
        invalid = copy.deepcopy(fields)
        invalid["neutral"]["usefulness"] = bad
        assert client.put(url + "/evaluation", json=invalid).status_code == 422
    blank = copy.deepcopy(fields)
    blank["neutral"]["explanation"] = "   "
    assert client.put(url + "/evaluation", json=blank).status_code == 422
    saved = client.put(url + "/evaluation", json=fields)
    assert saved.status_code == 200 and saved.json()["version"] == 2
    assert client.put(url + "/evaluation", json=fields).status_code == 409
    assert client.get(url + "/export").json()["evaluation"]["neutral"]["coherence"] == 0
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('other-api') RETURNING id").fetchone()["id"]
    app = create_app(db.settings)
    app.dependency_overrides[owner_id] = lambda: other
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as foreign:
        assert foreign.get(url).status_code == 404
        assert foreign.put(url + "/evaluation", json=fields).status_code == 404
        assert foreign.get(url + "/export").status_code == 404
        assert foreign.delete(url + "?version=2&confirmed=true").status_code == 404
    assert client.delete(url + "?version=2").status_code == 422
    assert client.delete(url + "?version=2&confirmed=true").status_code == 204
    assert client.get(url).status_code == 404
