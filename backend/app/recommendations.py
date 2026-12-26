"""Local, explainable recommendations. No model or network calls."""
import hashlib
import json
import re
from collections import defaultdict

from psycopg.types.json import Jsonb

from .db import lock_owner
from .errors import Problem

STOP = set("этого этой эти того чтобы когда если как что для или при про без над под мне мой моя мои хочу хочу бы из на по о об и в с к у the and for with about".split())
POSITIVE = {"sustained", "situational", "potential"}
BLOCKED = {"not_interested", "do_not_discuss"}


def words(text):
    # A deliberately small, deterministic prefix match for inflected words.
    return {w[:5] for w in re.findall(r"[^\W\d_]+", (text or "").casefold())
            if len(w) >= 4 and w not in STOP}


def signature(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, default=str, sort_keys=True).encode()).hexdigest()


def get_settings(conn, owner):
    row = conn.execute("SELECT use_interests,use_portrait,interest_ids,version FROM recommendation_settings WHERE owner_id=%s",
                       (owner,)).fetchone()
    if not row:
        return {"use_interests": False, "use_portrait": False, "interest_ids": [], "version": 0}
    return {**row, "interest_ids": [str(x) for x in row["interest_ids"]]}


def topic_rows(conn, owner):
    return conn.execute("""SELECT t.id,t.name,p.status,p.updated_at FROM interest_topics t
        LEFT JOIN interest_preferences p ON p.topic_id=t.id AND p.owner_id=%s
        WHERE t.owner_id IS NULL OR t.owner_id=%s ORDER BY t.name_key,t.id""", (owner, owner)).fetchall()


def save_settings(db, owner, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        current = get_settings(conn, owner)
        if current["version"] != fields.version:
            raise Problem("recommendation_version")
        allowed = {str(r["id"]) for r in topic_rows(conn, owner) if r["status"] not in BLOCKED}
        ids = [str(x) for x in fields.interest_ids]
        if len(set(ids)) != len(ids) or not set(ids) <= allowed or (ids and not fields.use_interests):
            raise Problem("recommendation_interest")
        conn.execute("""INSERT INTO recommendation_settings(owner_id,use_interests,use_portrait,interest_ids)
            VALUES (%s,%s,%s,%s::uuid[]) ON CONFLICT(owner_id) DO UPDATE SET
            use_interests=excluded.use_interests,use_portrait=excluded.use_portrait,interest_ids=excluded.interest_ids,
            version=recommendation_settings.version+1,updated_at=clock_timestamp()""",
            (owner, fields.use_interests, fields.use_portrait, ids))
        return get_settings(conn, owner)


def source(kind, item, label, text, *revision):
    return {"kind": kind, "id": str(item), "label": label, "text": text,
            "signature": signature(label, text, *revision)}


def ref(s):
    return {k: s[k] for k in ("kind", "id", "signature")}


def public_source(s):
    return {k: s[k] for k in ("kind", "id", "label")}


def catalog(conn, owner, settings):
    books = conn.execute("SELECT id,title,author,version FROM books WHERE owner_id=%s AND status='ready' ORDER BY id",
                         (owner,)).fetchall()
    nodes = conn.execute("""SELECT n.id,n.name,n.description,n.version FROM knowledge_nodes n
        WHERE n.owner_id=%s AND n.status='confirmed' AND EXISTS
        (SELECT 1 FROM knowledge_sources s WHERE (s.owner_id,s.node_id)=(n.owner_id,n.id)) ORDER BY n.id""",
        (owner,)).fetchall()
    book_ids = {str(b["id"]) for b in books}
    node_ids = {str(n["id"]) for n in nodes}
    targets, bases = {}, defaultdict(list)
    for b in books:
        key = ("book", str(b["id"]))
        s = source("book", b["id"], b["title"], b["title"] + " " + b["author"], b["version"])
        targets[key] = s
        bases[key].append(s)
    node_sources = {}
    for n in nodes:
        key = ("knowledge", str(n["id"]))
        s = source("knowledge", n["id"], n["name"], n["name"] + " " + n["description"], n["version"])
        targets[key] = s
        node_sources[key[1]] = s
        bases[key].append(s)
    links = defaultdict(set)
    for r in conn.execute("""SELECT s.node_id,b.book_id FROM knowledge_sources s JOIN book_sections b
        ON (b.owner_id,b.id)=(s.owner_id,s.book_section_id) WHERE s.owner_id=%s AND s.source_type='book_fragment'""",
        (owner,)):
        n, b = str(r["node_id"]), str(r["book_id"])
        if n in node_ids and b in book_ids:
            links[n].add(b)
            bases[("book", b)].append(node_sources[n])
    for e in conn.execute("""SELECT e.id,e.from_id,e.to_id,e.kind,e.explanation,e.version FROM knowledge_edges e
        WHERE e.owner_id=%s AND e.status='confirmed' ORDER BY e.id""", (owner,)):
        a, b = str(e["from_id"]), str(e["to_id"])
        if a not in node_ids or b not in node_ids:
            continue
        label = node_sources[a]["label"] + " · " + node_sources[b]["label"]
        s = source("edge", e["id"], label, label + " " + e["explanation"], e["version"], e["kind"])
        for book in sorted(links[a] | links[b]):
            bases[("book", book)].append(s)
    for c in conn.execute("""SELECT id,topic,version FROM book_connections
        WHERE owner_id=%s AND status='confirmed' AND NOT sources_changed ORDER BY id""", (owner,)):
        members = {str(r["book_id"]) for r in conn.execute("""SELECT DISTINCT f.book_id FROM book_connection_fragments f
            JOIN books b ON (b.owner_id,b.id)=(f.owner_id,f.book_id) AND b.status='ready'
            JOIN book_sections s ON (s.owner_id,s.id)=(f.owner_id,f.section_id)
            WHERE f.owner_id=%s AND f.connection_id=%s AND btrim(substring(s.content FROM f.offset_char+1 FOR 3000))<>''""",
            (owner, c["id"]))}
        if len(members) < 2:
            continue
        s = source("connection", c["id"], c["topic"], c["topic"], c["version"], sorted(members))
        for book in sorted(members & book_ids):
            bases[("book", book)].append(s)
    interests = []
    if settings["use_interests"]:
        selected = set(settings["interest_ids"])
        for r in topic_rows(conn, owner):
            if r["status"] in BLOCKED:
                continue
            explicit = str(r["id"]) in selected
            if not explicit and (selected or r["status"] not in POSITIVE):
                continue
            s = source("interest", r["id"], r["name"], r["name"], r["status"], r["updated_at"])
            interests.append(s)
            key = ("interest", s["id"])
            targets[key] = s
            bases[key].append(s)
    portraits = []
    if settings["use_portrait"]:
        for p in conn.execute("""SELECT p.id,p.content,p.version FROM portrait_items p WHERE p.owner_id=%s
            AND p.actuality='current' AND (p.valid_from IS NULL OR p.valid_from<=CURRENT_DATE)
            AND (p.valid_until IS NULL OR p.valid_until>=CURRENT_DATE)
            AND (p.origin='direct_statement' OR p.confirmation='confirmed')
            AND (p.origin='direct_statement' OR EXISTS (SELECT 1 FROM portrait_item_sources x
              JOIN portrait_sources s ON (s.owner_id,s.id)=(x.owner_id,x.source_id)
              WHERE (x.owner_id,x.item_id)=(p.owner_id,p.id) AND (s.kind='manual' OR s.message_id IS NOT NULL)))
            ORDER BY p.id""", (owner,)):
            portraits.append(source("portrait", p["id"], p["content"][:140], p["content"], p["version"]))
    return targets, bases, interests, portraits


def candidates(conn, owner, goal, settings):
    targets, bases, interests, portraits = catalog(conn, owner, settings)
    goal_words = words(goal)
    selected = set(settings["interest_ids"])
    result = {}
    for key in sorted(targets):
        reasons = []
        seen = set()
        def add(s, basis, context=None):
            identity = (s["kind"], s["id"], basis, context["id"] if context else "")
            if identity in seen:
                return
            seen.add(identity)
            record = {**ref(s), "basis": basis}
            if context:
                record["context"] = ref(context)
            reasons.append((record, {**public_source(s), "basis": basis, "excerpt": s["text"][:240],
                                     "context": public_source(context) if context else None}))
        for s in bases[key]:
            sw = words(s["text"])
            if sw & goal_words:
                add(s, "goal")
            if key[0] == "interest" and key[1] in selected and s["id"] == key[1]:
                add(s, "selected")
            if key[0] != "interest":
                for context in interests:
                    if sw & words(context["text"]):
                        add(s, "interest", context)
                for context in portraits:
                    if sw & words(context["text"]):
                        add(s, "portrait", context)
        if reasons:
            weights = {"goal": 5, "selected": 4, "interest": 4, "portrait": 2}
            result[key] = {"target": targets[key], "reasons": reasons,
                           "score": sum(weights[r["basis"]] for r, _ in reasons)}
    return result, targets


def reason_key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def run_row(conn, owner, run_id):
    row = conn.execute("SELECT id,goal,settings,created_at FROM recommendation_runs WHERE owner_id=%s AND id=%s",
                       (owner, run_id)).fetchone()
    if not row:
        raise Problem("not_found")
    return row


def render_run(conn, owner, run_id, *, include_rejected=False):
    run = run_row(conn, owner, run_id)
    # Current permissions always take precedence over a historical run's settings.
    live, targets = candidates(conn, owner, run["goal"], get_settings(conn, owner))
    rows = conn.execute("""SELECT e.id,e.target_kind,e.target_id,e.reasons,e.score,
        coalesce(d.state,'none') AS state,coalesce(d.version,0) AS decision_version,
        coalesce(d.reason,'') AS decision_reason FROM recommendation_entries e
        LEFT JOIN recommendation_decisions d ON
          (d.owner_id,d.target_kind,d.target_id)=(e.owner_id,e.target_kind,e.target_id)
        WHERE e.owner_id=%s AND e.run_id=%s ORDER BY e.score DESC,e.target_kind,e.target_id""",
        (owner, run_id)).fetchall()
    items = []
    for row in rows:
        key = (row["target_kind"], str(row["target_id"]))
        if row["state"] == "rejected" and not include_rejected:
            continue
        target = targets.get(key)
        if not target and not include_rejected:
            continue
        current = live.get(key, {}).get("reasons", [])
        valid = {reason_key(record): display for record, display in current}
        reasons = [valid[reason_key(r)] for r in row["reasons"] if reason_key(r) in valid]
        items.append({"id": row["id"], "target_kind": key[0], "target_id": key[1],
                      "title": target["label"] if target else None, "available": bool(target),
                      "insufficient": len(reasons) < len(row["reasons"]) or not reasons,
                      "reasons": reasons, "state": row["state"], "decision_version": row["decision_version"],
                      "decision_reason": row["decision_reason"]})
    return {**run, "items": items}


def create_run(db, owner, goal):
    with db.connect() as conn:
        lock_owner(conn, owner)
        settings = get_settings(conn, owner)
        found, _ = candidates(conn, owner, goal, settings)
        rejected = {(r["target_kind"], str(r["target_id"])) for r in conn.execute(
            "SELECT target_kind,target_id FROM recommendation_decisions WHERE owner_id=%s AND state='rejected'", (owner,))}
        run_id = conn.execute("INSERT INTO recommendation_runs(owner_id,goal,settings) VALUES (%s,%s,%s) RETURNING id",
                              (owner, goal, Jsonb(settings))).fetchone()["id"]
        for key, candidate in sorted(found.items(), key=lambda pair: (-pair[1]["score"], pair[0])):
            if key in rejected:
                continue
            conn.execute("""INSERT INTO recommendation_entries(owner_id,run_id,target_kind,target_id,reasons,score)
                VALUES (%s,%s,%s,%s,%s,%s)""",
                (owner, run_id, *key, Jsonb([r for r, _ in candidate["reasons"]]), candidate["score"]))
        return render_run(conn, owner, run_id)


def latest(db, owner):
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM recommendation_runs WHERE owner_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
                           (owner,)).fetchone()
        return render_run(conn, owner, row["id"]) if row else None


def get_run(db, owner, run_id):
    with db.connect() as conn:
        return render_run(conn, owner, run_id)


def decisions(db, owner):
    with db.connect() as conn:
        rows = conn.execute("""SELECT d.entry_id,e.run_id FROM recommendation_decisions d
            JOIN recommendation_entries e ON (e.owner_id,e.id)=(d.owner_id,d.entry_id)
            WHERE d.owner_id=%s AND d.state<>'none' ORDER BY d.updated_at DESC""", (owner,)).fetchall()
        runs = {}
        result = []
        for row in rows:
            if row["run_id"] not in runs:
                runs[row["run_id"]] = {x["id"]: x for x in render_run(conn, owner, row["run_id"], include_rejected=True)["items"]}
            item = runs[row["run_id"]].get(row["entry_id"])
            if item:
                result.append({**item, "run_id": row["run_id"]})
        return result


def decide(db, owner, entry_id, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        entry = conn.execute("""SELECT run_id,target_kind,target_id FROM recommendation_entries
            WHERE owner_id=%s AND id=%s""", (owner, entry_id)).fetchone()
        if not entry:
            raise Problem("not_found")
        key = (owner, entry["target_kind"], entry["target_id"])
        previous = conn.execute("""SELECT version FROM recommendation_decisions
            WHERE (owner_id,target_kind,target_id)=(%s,%s,%s)""", key).fetchone()
        if (previous["version"] if previous else 0) != fields.version:
            raise Problem("recommendation_version")
        if fields.state == "saved":
            current = next((x for x in render_run(conn, owner, entry["run_id"], include_rejected=True)["items"]
                            if x["id"] == entry_id), None)
            if not current or not current["available"] or not current["reasons"]:
                raise Problem("recommendation_unavailable")
        conn.execute("""INSERT INTO recommendation_decisions(owner_id,target_kind,target_id,entry_id,state,reason,version)
            VALUES (%s,%s,%s,%s,%s,%s,1) ON CONFLICT(owner_id,target_kind,target_id) DO UPDATE SET
            entry_id=excluded.entry_id,state=excluded.state,reason=excluded.reason,
            version=recommendation_decisions.version+1,updated_at=clock_timestamp()""",
            (*key, entry_id, fields.state, fields.reason))
        return render_run(conn, owner, entry["run_id"], include_rejected=True)
