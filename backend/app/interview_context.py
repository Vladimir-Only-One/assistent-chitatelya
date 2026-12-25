from . import interests, portrait


def interview_context(conn, owner, session, text=""):
    state = session.get("state", {})
    ranked = []
    blocked_labels = set()
    words = set(text.casefold().split())
    if session["mode"] == "interview":
        rows = interests.topics_for_owner(conn, owner)
        blocked = set(state.get("blocked_topics", [])) | {
            str(row["id"]) for row in rows if (row["preference"] or {}).get("status") == "do_not_discuss"
        }
        children = {}
        for row in rows:
            children.setdefault(str(row["parent_id"]), []).append(str(row["id"]))
        pending = list(blocked)
        while pending:
            for child in children.get(pending.pop(), []):
                if child not in blocked:
                    pending.append(child)
                    blocked.add(child)
        weight = {"sustained": 3, "situational": 2, "potential": 1}
        for row in rows:
            topic_id = str(row["id"])
            name = row["name"]
            if topic_id in blocked:
                blocked_labels.add(name.casefold())
                continue
            preference = row["preference"] or {}
            status = preference.get("status")
            if status not in weight:
                continue
            motives = [value[:100] for value in preference["motives"][:3]]
            score = (4 * bool(words.intersection(name.casefold().split())) + weight[status]
                     - 3 * (topic_id in state.get("discussed", [])))
            ranked.append((score, dict(id=topic_id, name=name, status=status, motives=motives)))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    context = []
    if session["use_portrait"]:
        ranked_items = [row for row in portrait.list_items(conn, owner, view="active") if
                        (row["origin"] == "direct_statement" or row["confirmation"] == "confirmed")
                        and not any(label in row["content"].casefold() for label in blocked_labels)
                        and (session["mode"] != "interview" or str(row["topic_id"]) not in blocked)]
        ranked_items.sort(key=lambda row: len(words.intersection(row["content"].casefold().split())), reverse=True)
        context = [dict(id=str(row["id"]), version=row["version"], kind=row["kind"], content=row["content"][:330],
                        conditions=(row["conditions"] or "")[:160], origin=row["origin"], confirmation=row["confirmation"])
                   for row in ranked_items[:3]]
    return {"interests": [row for _, row in ranked[:6]], "portrait": context, "blocked_labels": blocked_labels}


def bounded_messages(messages, chars):
    result = []
    remaining = chars
    for row in reversed(messages[-12:]):
        if result and remaining <= 0:
            break
        content = row["content"] if not result else row["content"][:remaining]
        result.append(dict(id=str(row["id"]), role=row["role"], content=content))
        remaining -= len(content)
    return list(reversed(result))


def opening(session, context):
    if session["mode"] != "interview":
        return "О чём вы хотели бы поговорить?"
    topics = context["interests"]
    if not topics:
        return "Какие направления или конкретные вопросы вам сейчас интересны?"
    return "Какую из отмеченных в карте интересов тем вы хотели бы обсудить сегодня?"


def decide_topic(state, decision):
    state = dict(state)
    pending = state.pop("pending", None)
    if decision == "allow":
        state["allowed"] = pending
        return state
    skipped = (pending or state.get("active_plan") or {})
    state.pop("allowed", None)
    state.pop("active_plan", None)
    state["companion_turn"] = 0
    topics = skipped.get("topic_ids", [])
    if len(topics) == 1:
        state["blocked_topics"] = list(dict.fromkeys([*state.get("blocked_topics", []), *topics]))
    elif len(topics) > 1:
        state["declined_pairs"] = [*state.get("declined_pairs", []), sorted(topics)]
    if skipped.get("label") and skipped.get("kind") != "clarify":
        state["declined_labels"] = list(dict.fromkeys([*state.get("declined_labels", []), skipped["label"].casefold()]))
    if skipped.get("sensitive"):
        state["sensitive_declined"] = True
    return state
