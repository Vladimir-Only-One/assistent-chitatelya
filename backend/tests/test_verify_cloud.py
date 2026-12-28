import json
import pytest

from app.cloud_verify import validate_origin, verify


@pytest.mark.parametrize("origin", ["http://example.org", "https://user@example.org", "https://example.org/path",
                                     "https://example.org?x=1", "https://*.example.org"])
def test_reject_invalid_origins(origin):
    with pytest.raises(ValueError):
        validate_origin(origin)


def test_read_only_checks_without_network():
    calls = []
    def get(origin, path):
        calls.append((origin, path))
        if path == "/api/health":
            return 200, {}, json.dumps({"status": "ok"})
        if path == "/api/auth/session":
            return 200, {"Cache-Control": "no-store"}, json.dumps({"mode": "cloud", "authenticated": False})
        return 401, {}, ""
    assert verify("https://reader.example/", get)
    assert len(calls) == 3


def test_public_books_are_rejected():
    def get(origin, path):
        if path == "/api/health":
            return 200, {}, '{"status":"ok"}'
        if path == "/api/auth/session":
            return 200, {"Cache-Control": "no-store"}, '{"mode":"cloud","authenticated":false}'
        return 200, {}, "[]"
    with pytest.raises(ValueError, match="Book API"):
        verify("https://reader.example", get)
