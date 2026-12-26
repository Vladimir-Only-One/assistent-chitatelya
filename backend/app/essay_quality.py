"""Local review of the immutable 12.2 pilot; no provider calls."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from . import ai_usage, essay_pilot, quality_comparison
from .db import lock_owner
from .errors import Problem
from .reading_contracts import EssayDraft
from .reading_verify import word_count

MANIFEST = "209fd4eae911a9e3a7fbe6d805010bac10acc2320280e49fb7f929c70d1dc3ef"
MODES = ("neutral", "moderate")
FILES = ("plan.json", "neutral.json", "moderate.json", "result.json")
CHECKS = ("facts", "references", "quotes", "interpretations", "context")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Rating(Strict):
    usefulness: int | None = Field(default=None, strict=True, ge=0, le=2)
    coherence: int | None = Field(default=None, strict=True, ge=0, le=2)
    facts: Literal["pending", "pass", "issues"] = "pending"
    references: Literal["pending", "pass", "issues"] = "pending"
    quotes: Literal["pending", "pass", "issues"] = "pending"
    interpretations: Literal["pending", "pass", "issues"] = "pending"
    context: Literal["pending", "pass", "issues"] = "pending"
    comments: str = Field(default="", max_length=3000)
    fragments: list[UUID] = Field(default_factory=list, max_length=4)


class Evaluation(Strict):
    version: int = Field(strict=True, ge=1)
    neutral: Rating
    moderate: Rating
    decision: Literal["accept_research", "revise", "reject"] | None = None
    differences: str = Field(default="", max_length=3000)


class ImportRequest(Strict):
    source: str = Field(min_length=1, max_length=1024)


def invalid():
    raise Problem("essay_import_invalid")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_pair(path):
    try:
        root = quality_comparison.local_directory(Path(path))
    except Problem:
        invalid()
    missing = [name for name in FILES if not (root / name).is_file()]
    if missing:
        raise Problem("essay_import_missing", files=missing)
    try:
        plan = quality_comparison.read_json(root, "plan.json")
        manifest = plan["manifest"]
        if (plan["manifest_sha256"] != MANIFEST or sha(essay_pilot.json_bytes(manifest).decode("utf-8")) != MANIFEST
                or manifest["model"] != essay_pilot.MODEL or manifest["operation"] != "reading_pilot"
                or manifest["policy"]["pilot_id"] != essay_pilot.PILOT_ID):
            invalid()
        result = quality_comparison.read_json(root, "result.json")
        if (result["manifest_sha256"] != MANIFEST or result["status"] != "stopped"
                or result["error_code"] != "reading_invalid" or len(result["ledger"]) != 2
                or len(result["results"]) != 1 or result["results"][0]["mode"] != "neutral"):
            invalid()
        requests = manifest["requests"]
        if len(requests) != 2 or {r["mode"] for r in requests} != set(MODES):
            invalid()
        pair, materials = {}, {}
        for request in requests:
            mode = request["mode"]
            answer = quality_comparison.read_json(root, mode + ".json")
            digest = ai_usage.payload_digest("reading_pilot", manifest["model"], request["payload"],
                                             manifest["max_output_tokens"])
            usage = answer["usage"]
            UUID(usage["id"])
            entry = next(r for r in result["ledger"] if r["id"] == usage["id"])
            if (digest != request["sha256"] or digest != answer["sha256"] or digest != entry["payload_hash"]
                    or answer["mode"] != mode or answer["model"] != manifest["model"]
                    or usage["model"] != manifest["model"] or usage["status"] != "succeeded"
                    or entry["status"] != "succeeded" or not isinstance(answer["answer"], str)
                    or not 1 <= len(answer["answer"]) <= 65536 or "\x00" in answer["answer"]
                    or any(usage[k] != entry[k] for k in ("input_tokens", "output_tokens", "cached_tokens"))
                    or any(Decimal(usage[k]) != Decimal(entry[k]) for k in ("reserved_usd", "accounted_usd"))
                    or answer["input_tokens"] != usage["input_tokens"]
                    or answer["output_tokens"] != usage["output_tokens"]
                    or answer["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
                invalid()
            material = json.loads(request["payload"]["turns"][0]["content"])
            if material != essay_pilot.material([] if mode == "neutral" else [essay_pilot.CONTEXT]):
                invalid()
            EssayDraft.model_validate_json(answer["answer"])
            pair[mode] = {"answer": answer["answer"], "usage": usage, "digest": digest}
            materials[mode] = material
        if pair["neutral"]["usage"]["id"] == pair["moderate"]["usage"]["id"]:
            invalid()
        neutral = result["results"][0]
        if neutral["sha256"] != pair["neutral"]["digest"] or neutral["usage"] != pair["neutral"]["usage"]:
            invalid()
        return pair, materials
    except (KeyError, TypeError, ValueError, StopIteration, ArithmeticError, Problem):
        invalid()


def diagnostics(answer, mode):
    draft = EssayDraft.model_validate_json(answer)
    missing = [{"note": i, "paragraph": n.paragraph, "kind": n.kind}
               for i, n in enumerate(draft.notes) if n.kind != "external" and not n.chunk_id]
    try:
        stats = essay_pilot.validate_draft(answer, mode)[1]
        return {"passed": True, "words": stats["words"], "missing_sources": []}
    except Problem as error:
        return {"passed": False, "code": error.code, "missing_sources": missing,
                "words": sum(word_count(p.text) for p in draft.paragraphs)}


def import_pair(db, owner, path):
    pair, materials = read_pair(path)
    with db.connect() as conn:
        lock_owner(conn, owner)
        local = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()
        if not local or local["id"] != owner:
            raise Problem("not_found")
        rows = conn.execute("SELECT * FROM ai_usage WHERE pilot_id=%s", (essay_pilot.PILOT_ID,)).fetchall()
        ledger = {str(r["id"]): r for r in rows}
        if len(rows) != 2:
            invalid()
        metadata = {"provenance": "local_pilot_files", "response_authenticated": False,
                    "material": materials, "modes": {}, "corrected_schema_real_tested": False,
                    "correction_test": "Подставной транспорт. Реальный ответ по исправленной схеме не получен."}
        for mode in MODES:
            usage = pair[mode]["usage"]
            row = ledger.get(usage["id"])
            try:
                if (not row or row["payload_hash"] != pair[mode]["digest"] or row["operation"] != "reading_pilot"
                        or row["model"] != usage["model"] or row["status"] != "succeeded"
                        or row["policy_version"] != usage["policy_version"] or row["price_version"] != usage["price_version"]
                        or any(row[k] != usage[k] for k in ("input_tokens", "output_tokens", "cached_tokens"))
                        or any(row[k] != Decimal(usage[k]) for k in ("reserved_usd", "accounted_usd"))):
                    invalid()
            except (KeyError, TypeError, ArithmeticError):
                invalid()
            metadata["modes"][mode] = {"usage_id": usage["id"], "request_sha256": pair[mode]["digest"],
                "model": row["model"], "input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"],
                "accounted_usd": str(row["accounted_usd"]), "status": row["status"],
                "automatic": diagnostics(pair[mode]["answer"], mode)}
        hashes = {m: sha(pair[m]["answer"]) for m in MODES}
        existing = conn.execute("SELECT * FROM essay_quality_reviews WHERE owner_id=%s AND manifest_sha256=%s",
                                (owner, MANIFEST)).fetchone()
        if existing:
            if existing["deleted_at"] or existing["answer_hashes"] != hashes or existing["metadata"] != metadata:
                raise Problem("quality_conflict")
            return existing["id"], False
        identity = uuid4()
        conn.execute("""INSERT INTO essay_quality_reviews
            (id,owner_id,manifest_sha256,metadata,neutral_answer,moderate_answer,answer_hashes)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""", (identity, owner, MANIFEST, Jsonb(metadata),
            pair["neutral"]["answer"], pair["moderate"]["answer"], Jsonb(hashes)))
        return identity, True


def get_row(conn, owner, identity, lock=False):
    row = conn.execute("SELECT * FROM essay_quality_reviews WHERE owner_id=%s AND id=%s AND deleted_at IS NULL"
                       + (" FOR UPDATE" if lock else ""), (owner, identity)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def public(row):
    data = {k: row[k] for k in ("id", "manifest_sha256", "metadata", "answer_hashes", "evaluation", "version",
                                "created_at", "updated_at")}
    data["answers"] = {m: json.loads(row[m + "_answer"]) for m in MODES}
    return data


def save(db, owner, identity, evaluation):
    with db.connect() as conn:
        row = get_row(conn, owner, identity, lock=True)
        if row["version"] != evaluation.version:
            raise Problem("quality_conflict")
        allowed = {c["id"] for c in row["metadata"]["material"]["neutral"]["chunks"]}
        if any(str(i) not in allowed for m in MODES for i in getattr(evaluation, m).fragments):
            raise Problem("invalid_request")
        value = evaluation.model_dump(mode="json", exclude={"version"})
        conn.execute("""UPDATE essay_quality_reviews SET evaluation=%s, version=version+1, updated_at=now()
                        WHERE owner_id=%s AND id=%s""", (Jsonb(value), owner, identity))
        return public(get_row(conn, owner, identity))


def delete(db, owner, identity, version):
    with db.connect() as conn:
        row = get_row(conn, owner, identity, lock=True)
        if row["version"] != version:
            raise Problem("quality_conflict")
        conn.execute("""UPDATE essay_quality_reviews SET metadata=NULL, neutral_answer=NULL, moderate_answer=NULL,
            answer_hashes=NULL, evaluation=NULL, deleted_at=now(), updated_at=now(), version=version+1
            WHERE owner_id=%s AND id=%s""", (owner, identity))
