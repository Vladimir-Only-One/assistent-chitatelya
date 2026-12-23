import logging
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders

from .errors import problem_response

LOGGER = logging.getLogger("reader.api")
MAX_BODY_BYTES = 16_384
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class LocalRequests:
    def __init__(self, app, origin: str):
        self.app = app
        self.origin = origin
        self.host = urlsplit(origin).netloc

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        correlation_id = uuid4()
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        headers = Headers(scope=scope)
        method = scope["method"]
        response_started = False

        async def send_with_headers(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Correlation-ID"] = str(correlation_id)
                response_headers["Cache-Control"] = "no-store"
                response_headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        async def reject(code):
            await problem_response(code, correlation_id)(scope, receive, send_with_headers)

        if headers.getlist("host") != [self.host]:
            await reject("invalid_host")
            return
        origins = headers.getlist("origin")
        invalid_origin = (origins and origins != [self.origin]) or headers.get("sec-fetch-site") == "cross-site"
        if invalid_origin or (method in MUTATING_METHODS and origins != [self.origin]):
            await reject("invalid_origin")
            return

        receive_request = receive
        if method in MUTATING_METHODS:
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body.extend(message.get("body", b""))
                if len(body) > MAX_BODY_BYTES:
                    await reject("body_too_large")
                    return
                if not message.get("more_body", False):
                    break
            if body and headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                await reject("invalid_request")
                return

            delivered = False

            async def receive_request():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

        try:
            await self.app(scope, receive_request, send_with_headers)
        except Exception:
            LOGGER.error("request_failed correlation_id=%s", correlation_id)
            if not response_started:
                await reject("internal_error")
