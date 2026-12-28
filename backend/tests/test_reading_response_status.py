from decimal import Decimal
from types import SimpleNamespace

import pytest

from app import full_reading as full, ai_usage
from app.full_reading_transport import parse_response


class UnreadableResponse:
    def __init__(self, status, details=None, output=(), error=None):
        self.status = status
        self.incomplete_details = details
        self.output = output
        self.error = error

    @property
    def output_text(self):
        raise AssertionError("Text must not be read before checking status")


@pytest.mark.parametrize("status,reason,code,detail", [
    ("incomplete", "max_output_tokens", "reading_incomplete", "max_output_tokens"),
    ("incomplete", "content_filter", "reading_incomplete", "content_filter"),
    ("in_progress", None, "reading_incomplete", "unspecified"),
    ("completed", "max_output_tokens", "reading_incomplete", "max_output_tokens"),
    ("failed", None, "reading_response_failed", "response_failed"),
])
def test_status_is_checked_before_text(status, reason, code, detail):
    response = UnreadableResponse(status, SimpleNamespace(reason=reason) if reason else None)
    with pytest.raises(full.InvalidReadingOutput) as exc:
        parse_response(response)
    assert exc.value.code == code
    assert exc.value.details == {"validation_reason": detail}


def test_refusal_is_distinct_from_invalid_json():
    response = UnreadableResponse("completed", output=[SimpleNamespace(
        type="message", content=[SimpleNamespace(type="refusal", refusal="private provider text")])])
    with pytest.raises(full.InvalidReadingOutput) as exc:
        parse_response(response)
    assert exc.value.code == "reading_refused"
    assert exc.value.details == {"validation_reason": "refusal"}
    with pytest.raises(full.InvalidReadingOutput) as exc:
        parse_response(SimpleNamespace(status="completed", output=[], output_text='{"summary":'))
    assert exc.value.code == "reading_invalid"
    assert exc.value.details == {"validation_reason": "json"}
    assert parse_response(SimpleNamespace(status="completed", output=[], output_text='{"ok":true}')) == {"ok": True}


def test_full_reading_reserve_uses_new_limits():
    _, _, rates = ai_usage.load_price(full.MODEL, "responses")
    steps = [{"kind": "part"}] * 11 + [{"kind": "merge"}] * 6 + [{"kind": "essay"}]
    assert sum(full.OUTPUT[s["kind"]] for s in steps) == 900000
    assert sum((ai_usage.cost(full.INPUT, full.OUTPUT[s["kind"]], 0, rates) for s in steps), Decimal(0)) == Decimal("0.522")
