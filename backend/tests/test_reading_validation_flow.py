import pytest

from app import full_reading as full, jobs, reading
from app.errors import Problem
from app.full_reading_transport import FixtureTransport
from test_full_reading import setup, preview, launch


def test_received_invalid_output_is_failed_without_retry(client, db, monkeypatch):
    path, book, owner = setup(client, db)
    plan = preview(client, path)
    monkeypatch.setattr(full, "live_approval", lambda *args: True)
    launched = launch(client, path, plan, "live")
    assert launched.status_code == 202
    claim = jobs.claim_job(db)

    class Bad(FixtureTransport):
        calls = 0

        def call(self, kind, payload, **kwargs):
            self.calls += 1
            result = super().call(kind, payload, **kwargs)
            result["claims"][0]["quote"] = "Invented quote"
            return result

    transport = Bad()
    with pytest.raises(Problem, match="reading_invalid"):
        full.process(db, claim, transport)
    reading.fail(db, claim, "reading_invalid")
    detail = client.get(path + "/full-readings/" + plan["id"]).json()
    assert detail["state"] == "failed"
    assert detail["progress"][0]["validation_error"] == "quote"
    assert transport.calls == 1
    assert client.post(path + "/full-readings/" + plan["id"] + "/resume").status_code != 200


@pytest.mark.parametrize("code,reason", [
    ("reading_incomplete", "max_output_tokens"),
    ("reading_refused", "refusal"),
    ("reading_invalid", "json"),
])
def test_received_response_failure_stops_without_retry(client, db, monkeypatch, code, reason):
    path, book, owner = setup(client, db)
    plan = preview(client, path)
    monkeypatch.setattr(full, "live_approval", lambda *args: True)
    assert launch(client, path, plan, "live").status_code == 202
    claim = jobs.claim_job(db)

    class FailedResponse(FixtureTransport):
        calls = 0

        def call(self, kind, payload, **kwargs):
            self.calls += 1
            raise full.InvalidReadingOutput(reason, code)

    transport = FailedResponse()
    with pytest.raises(Problem) as exc:
        full.process(db, claim, transport)
    assert exc.value.code == code
    reading.fail(db, claim, code)
    detail = client.get(path + "/full-readings/" + plan["id"]).json()
    assert detail["state"] == "failed" and detail["error_code"] == code
    assert detail["progress"][0]["validation_error"] == reason
    assert transport.calls == 1
    assert client.post(path + "/full-readings/" + plan["id"] + "/resume").status_code != 200
