"""Local import and owner-scoped review of the accepted 11.2 pilot."""

import ctypes
import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from . import ai_usage, quality_pilot
from .db import lock_owner
from .errors import Problem

MANIFEST = "34b34d0626fbe21cd8c7d61ebe38a84b27dc92ef341099c7078d56129f031a4d"
MODES = ("neutral", "moderate")
CHECKS = ("facts", "references", "quotes", "interpretations", "context")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Rating(Strict):
    usefulness: int = Field(strict=True, ge=0, le=2)
    coherence: int = Field(strict=True, ge=0, le=2)
    facts: bool = Field(strict=True)
    references: bool = Field(strict=True)
    quotes: bool = Field(strict=True)
    interpretations: bool = Field(strict=True)
    context: bool = Field(strict=True)
    explanation: str = Field(min_length=1, max_length=3000)


class Evaluation(Strict):
    version: int = Field(strict=True, ge=1)
    neutral: Rating
    moderate: Rating
    decision: Literal["accept", "review", "reject"]
    notes: str = Field(max_length=3000)


def fail():
    raise Problem("quality_import")


def local_directory(path):
    """Only explicit local directories, without links or network drives."""
    path = Path(path)
    if not path.is_absolute():
        fail()
    if os.name == "nt":
        if len(path.drive) != 2 or path.drive[1] != ":":
            fail()
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.drive) + "\\") != 3:
            fail()
    try:
        resolved = path.resolve(strict=True)
        if os.path.normcase(str(resolved)) != os.path.normcase(str(path)) or not resolved.is_dir():
            fail()
        return resolved
    except OSError:
        fail()


def read_json(root, name):
    path = root / name
    try:
        stat = path.lstat()
        if (path.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400
                or path.resolve(strict=True).parent != root or not path.is_file() or stat.st_size > 131072):
            fail()
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        fail()


def read_pair(path):
    root = local_directory(path)
    try:
        plan = read_json(root, "plan.json")
        manifest = plan["manifest"]
        if (plan["manifest_sha256"] != MANIFEST or hashlib.sha256(quality_pilot.json_bytes(manifest)).hexdigest() != MANIFEST
                or manifest["policy"]["pilot_id"] != quality_pilot.PILOT_ID):
            fail()
        requests = manifest["requests"]
        result = read_json(root, "result.json")
        if (len(requests) != 2 or {r["mode"] for r in requests} != set(MODES)
                or result["manifest_sha256"] != MANIFEST or result["status"] != "succeeded"
                or len(result["results"]) != 2 or {r["mode"] for r in result["results"]} != set(MODES)):
            fail()
        pair = {}
        for request in requests:
            mode = request["mode"]
            answer = read_json(root, mode + ".json")
            entry = next(r for r in result["results"] if r["mode"] == mode)
            digest = ai_usage.payload_digest(manifest["operation"], manifest["model"], request["payload"],
                                             manifest["max_output_tokens"])
            usage = answer["usage"]
            if (digest != request["sha256"] or digest != answer["sha256"] or digest != entry["sha256"]
                    or usage != entry["usage"] or answer["mode"] != mode or answer["model"] != manifest["model"]
                    or not isinstance(answer["answer"], str) or not 1 <= len(answer["answer"]) <= 20000
                    or "\x00" in answer["answer"] or usage["status"] != "succeeded"
                    or answer["input_tokens"] != usage["input_tokens"]
                    or answer["output_tokens"] != usage["output_tokens"]
                    or answer["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
                fail()
            UUID(usage["id"])
            pair[mode] = {"answer": answer["answer"], "usage": usage, "digest": digest}
        if pair["neutral"]["usage"]["id"] == pair["moderate"]["usage"]["id"]:
            fail()
        return pair
    except (KeyError, TypeError, ValueError, StopIteration, ArithmeticError):
        fail()


def answer_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def import_pair(db, owner, path):
    pair = read_pair(path)
    with db.connect() as conn:
        lock_owner(conn, owner)
        # The historical ledger has no owner column. Only the single local profile
        # may import this pinned pilot; it is never available to other profiles.
        local = conn.execute("SELECT id FROM users WHERE username='local-test'").fetchone()
        if not local or local["id"] != owner:
            raise Problem("not_found")
        ledger = conn.execute("SELECT * FROM ai_usage WHERE pilot_id=%s", (quality_pilot.PILOT_ID,)).fetchall()
        if len(ledger) != 2:
            fail()
        by_id = {str(row["id"]): row for row in ledger}
        metadata = {"provenance": "local_pilot_files", "response_authenticated": False,
                    "goal": quality_pilot.GOAL,
                    "fragments": [{"id": f"F{i}", "text": t} for i, t in enumerate(quality_pilot.FRAGMENTS, 1)],
                    "selected_context": quality_pilot.CONTEXT_TEXT, "modes": {}}
        for mode in MODES:
            file = pair[mode]
            usage = file["usage"]
            row = by_id.get(usage["id"])
            try:
                if (not row or row["payload_hash"] != file["digest"] or row["model"] != usage["model"]
                        or row["model"] != quality_pilot.MODEL or row["operation"] != "technical"
                        or row["status"] != "succeeded" or row["policy_version"] != usage["policy_version"]
                        or row["price_version"] != usage["price_version"]
                        or any(row[k] != usage[k] for k in ("input_tokens", "output_tokens", "cached_tokens"))
                        or any(row[k] != Decimal(str(usage[k])) for k in ("reserved_usd", "accounted_usd"))):
                    fail()
            except (KeyError, TypeError, ArithmeticError):
                fail()
            metadata["modes"][mode] = {"usage_id": str(row["id"]), "request_sha256": row["payload_hash"],
                "model": row["model"], "policy_version": row["policy_version"], "price_version": row["price_version"],
                "created_at": row["created_at"].isoformat(), "input_tokens": row["input_tokens"],
                "output_tokens": row["output_tokens"], "cached_tokens": row["cached_tokens"],
                "reserved_usd": str(row["reserved_usd"]), "accounted_usd": str(row["accounted_usd"])}
        hashes = [answer_hash(pair[m]["answer"]) for m in MODES]
        existing = conn.execute("SELECT * FROM quality_comparisons WHERE owner_id=%s AND manifest_sha256=%s",
                                (owner, MANIFEST)).fetchone()
        if existing:
            if (existing["deleted_at"] or [existing["neutral_answer_sha256"], existing["moderate_answer_sha256"]] != hashes
                    or existing["metadata"] != metadata):
                raise Problem("quality_conflict")
            return existing["id"], False
        identity = uuid4()
        conn.execute("""INSERT INTO quality_comparisons (id,owner_id,manifest_sha256,metadata,neutral_answer,
            moderate_answer,neutral_answer_sha256,moderate_answer_sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (identity, owner, MANIFEST, Jsonb(metadata), pair["neutral"]["answer"], pair["moderate"]["answer"], *hashes))
        return identity, True


def get_row(conn, owner, identity, lock=False):
    row = conn.execute("SELECT * FROM quality_comparisons WHERE owner_id=%s AND id=%s AND deleted_at IS NULL"
                       + (" FOR UPDATE" if lock else ""), (owner, identity)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def public(row):
    return {k: row[k] for k in ("id", "manifest_sha256", "metadata", "neutral_answer", "moderate_answer",
                                "neutral_answer_sha256", "moderate_answer_sha256", "evaluation", "version",
                                "created_at", "updated_at")}


def save_evaluation(db, owner, identity, evaluation):
    with db.connect() as conn:
        row = get_row(conn, owner, identity, lock=True)
        if row["version"] != evaluation.version:
            raise Problem("quality_conflict")
        data = evaluation.model_dump(exclude={"version"})
        conn.execute("""UPDATE quality_comparisons SET evaluation=%s, version=version+1, updated_at=now()
                        WHERE owner_id=%s AND id=%s""", (Jsonb(data), owner, identity))
        return public(get_row(conn, owner, identity))


def delete(db, owner, identity, version):
    with db.connect() as conn:
        row = get_row(conn, owner, identity, lock=True)
        if row["version"] != version:
            raise Problem("quality_conflict")
        conn.execute("""UPDATE quality_comparisons SET metadata=NULL, neutral_answer=NULL, moderate_answer=NULL,
            neutral_answer_sha256=NULL, moderate_answer_sha256=NULL, evaluation=NULL, deleted_at=now(),
            updated_at=now(), version=version+1 WHERE owner_id=%s AND id=%s""", (owner, identity))
