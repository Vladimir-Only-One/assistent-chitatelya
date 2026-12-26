from collections import deque
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from uuid import uuid4

from .errors import Problem
from .interview_context import bounded_messages, opening
from .interview_model import FixtureInterview, OpenAIInterview, Usage, generate
from .interviews import creation_hash, public_session


TTL_SECONDS = 30 * 60
MAX_ENTRIES = 80


class PrivateSessions:
    def __init__(self):
        self.lock = RLock()
        self.sessions = {}
        self.budgets = {}

    def sweep(self):
        now = monotonic()
        for key in list(self.sessions):
            if self.sessions[key]["last_activity"] < now - TTL_SECONDS:
                del self.sessions[key]
        for key in list(self.budgets):
            if not self.budgets[key] or self.budgets[key][-1] <= now - 60:
                del self.budgets[key]

    def lookup(self, owner, session_id):
        self.sweep()
        row = self.sessions.get(session_id)
        if row is None or row["owner_id"] != owner:
            raise Problem("interview_session_gone")
        row["last_activity"] = monotonic()
        return row

    def view(self, row):
        session = public_session({key: row[key] for key in ("id", "mode", "use_portrait", "goal", "opening", "status",
                                                             "state", "scenario", "version", "created_at", "updated_at")})
        operations = [{key: value for key, value in operation.items() if key != "root"} for operation in row["operations"]]
        return {"session": session, "messages": [dict(message) for message in row["messages"]], "operations": operations,
                "scenario_events": [{k: v for k, v in event.items() if k != "request_key"} for event in row["events"]],
                "reflections": []}

    def create(self, owner, fields):
        with self.lock:
            self.sweep()
            if fields.request_key:
                old = next((row for row in self.sessions.values()
                            if row["owner_id"] == owner and row.get("creation_key") == fields.request_key), None)
                if old:
                    if old["creation_hash"] != creation_hash(fields):
                        raise Problem("request_key_conflict")
                    return self.view(old)
            if sum(row["owner_id"] == owner for row in self.sessions.values()) >= 3:
                raise Problem("local_limit")
            now = datetime.now(timezone.utc)
            session_id = uuid4()
            row = dict(id=session_id, owner_id=owner, mode="private", scenario=fields.scenario, use_portrait=False, goal=fields.goal or None,
                       opening=opening({"mode": "private"}, {}), status="active", state={}, version=1,
                       created_at=now, updated_at=now, operations=[], messages=[], last_activity=monotonic(),
                       creation_key=fields.request_key, creation_hash=creation_hash(fields),
                       events=[dict(id=uuid4(), request_key=uuid4(), scenario=fields.scenario, goal=fields.goal or None, created_at=now)])
            self.sessions[session_id] = row
            return self.view(row)

    def read(self, owner, session_id):
        with self.lock:
            return self.view(self.lookup(owner, session_id))

    def delete(self, owner, session_id):
        with self.lock:
            self.lookup(owner, session_id)
            del self.sessions[session_id]

    def change_scenario(self, owner, session_id, fields):
        with self.lock:
            row = self.lookup(owner, session_id)
            old = next((event for event in row["events"] if event["request_key"] == fields.request_key), None)
            if old:
                if (old["scenario"], old["goal"]) != (fields.scenario, fields.goal or None):
                    raise Problem("request_key_conflict")
                return self.view(row)
            if row["version"] != fields.version:
                raise Problem("interview_version_conflict", current_version=row["version"])
            now = datetime.now(timezone.utc)
            row["events"].append(dict(id=uuid4(), request_key=fields.request_key, scenario=fields.scenario,
                                      goal=fields.goal or None, created_at=now))
            row.update(scenario=fields.scenario, goal=fields.goal or None, state={}, updated_at=now, version=row["version"]+1)
            for operation in row["operations"]:
                if operation["status"] == "pending":
                    operation.update(status="failed", error_code="interview_scenario_changed")
            return self.view(row)

    def reserve(self, settings, owner, session_id, fields, correlation):
        row = self.lookup(owner, session_id)
        operations = row["operations"]
        old = next((entry for entry in operations if entry["request_key"] == fields.request_key), None)
        if old is not None:
            content = next(message["content"] for message in row["messages"] if message["id"] == old["message_id"])
            if old["retry_of"] != fields.retry_of or (fields.content is not None and fields.content != content):
                raise Problem("request_key_conflict")
            return row, old, None
        if len(operations) >= MAX_ENTRIES:
            raise Problem("local_limit")
        if any(entry["status"] == "pending" for entry in operations):
            raise Problem("conflict")
        times = self.budgets.setdefault(owner, deque())
        now = monotonic()
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= settings.chat_requests_per_minute:
            raise Problem("local_limit")

        timestamp = datetime.now(timezone.utc)
        if fields.retry_of:
            old = next((entry for entry in operations if entry["id"] == fields.retry_of), None)
            if old is None:
                raise Problem("not_found")
            recent = [entry for entry in operations if entry["root"] == old["root"]]
            if old["status"] != "failed" or recent[-1] is not old or len(recent) >= settings.chat_max_attempts:
                raise Problem("conflict")
            message = next(message for message in row["messages"] if message["id"] == old["message_id"])
            root = old["root"]
        else:
            if len(fields.content) > settings.chat_max_chars:
                raise Problem("invalid_request")
            message = dict(id=uuid4(), role="user", content=fields.content,
                           turn=max((entry["turn"] for entry in row["messages"]), default=0)+1, created_at=timestamp)
            row["messages"].append(message)
            root = fields.request_key
        times.append(now)
        operation = dict(id=uuid4(), request_key=fields.request_key, message_id=message["id"], retry_of=fields.retry_of,
                         status="pending", error_code=None, correlation_id=correlation, root=root, model=None,
                         input_tokens=None, output_tokens=None, total_tokens=None, duration_ms=None, created_at=timestamp)
        operations.append(operation)
        return row, operation, message

    def send(self, settings, provider, owner, session_id, fields, correlation):
        with self.lock:
            row, operation, message = self.reserve(settings, owner, session_id, fields, correlation)
            if message is None:
                if operation["status"] == "failed":
                    raise Problem(operation["error_code"], operation_id=str(operation["id"]))
                return self.view(row), operation["status"]
            stream = bounded_messages([entry for entry in row["messages"] if entry["turn"] <= message["turn"]], settings.chat_history_chars)
            state = {"mode": "private", "scenario": row["scenario"], "state": row["state"], "goal": row["goal"]}
        usage = Usage()
        started = monotonic()
        result, failure = None, None
        try:
            selected = FixtureInterview() if isinstance(provider, OpenAIInterview) else provider
            result = generate(selected, usage, state, stream, {"portrait": []})
        except Problem as error:
            failure = error.code
        with self.lock:
            row = self.lookup(owner, session_id)
            if operation["status"] != "pending":
                raise Problem(operation["error_code"], operation_id=str(operation["id"]))
            now = datetime.now(timezone.utc)
            operation.update(status="failed" if failure else "succeeded", model=usage.model, error_code=failure,
                             input_tokens=usage.input_tokens if usage.measured else None,
                             output_tokens=usage.output_tokens if usage.measured else None,
                             total_tokens=usage.total_tokens if usage.measured else None,
                             duration_ms=round((monotonic()-started)*1000))
            row["updated_at"] = now
            row["version"] += 1
            if failure:
                raise Problem(failure, operation_id=str(operation["id"]))
            row["state"] = result.state
            row["messages"].append(dict(id=uuid4(), role="assistant", content=result.text, turn=message["turn"], created_at=now))
            row["messages"].sort(key=lambda value: (value["turn"], value["role"] != "user"))
            return self.view(row), "succeeded"
