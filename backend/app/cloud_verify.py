"""Read-only HTTPS checks. No login, uploads, AI calls, or redirect following."""
import argparse
import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def validate_origin(value):
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.path not in ("", "/")
            or parts.query or parts.fragment or "*" in parts.netloc):
        raise ValueError("An exact HTTPS origin is required.")
    _ = parts.port
    return f"https://{parts.netloc}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(origin, path):
    opener = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(origin + path, headers={"Accept": "application/json"})
    try:
        response = opener.open(request, timeout=15)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("Response exceeds the check limit.")
        return response.status, response.headers, data


def verify(origin, get=fetch):
    origin = validate_origin(origin)
    status, _, body = get(origin, "/api/health")
    if status != 200 or json.loads(body).get("status") != "ok":
        raise ValueError("Health check failed.")
    status, headers, body = get(origin, "/api/auth/session")
    session = json.loads(body)
    if status != 200 or session.get("mode") != "cloud" or session.get("authenticated") is not False:
        raise ValueError("Unauthenticated cloud session check failed.")
    if "no-store" not in headers.get("Cache-Control", "").lower():
        raise ValueError("Session response must not be cached.")
    status, _, _ = get(origin, "/api/books")
    if status != 401:
        raise ValueError("Book API must reject unauthenticated access.")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--confirm-network", action="store_true", required=True)
    args = parser.parse_args()
    try:
        verify(args.origin)
    except (ValueError, OSError, urllib.error.URLError):
        parser.exit(1, "HTTPS checks failed. Inspect platform configuration securely.\n")
    print("Read-only HTTPS checks passed. Browser login and persistence still need manual verification.")


if __name__ == "__main__":
    main()
