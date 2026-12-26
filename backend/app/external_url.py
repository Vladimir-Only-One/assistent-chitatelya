"""Bounded HTTPS retrieval for explicitly allowlisted hosts. No proxy or automatic redirects."""
import http.client
import ipaddress
import socket
import ssl
import time
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from urllib.parse import urljoin, urlsplit


class UnsafeURL(ValueError):
    pass


_dns_slots = BoundedSemaphore(4)


def bounded_dns(host, timeout):
    deadline = time.monotonic() + timeout
    if not _dns_slots.acquire(timeout=timeout):
        raise TimeoutError("DNS capacity exhausted")
    result = Queue(maxsize=1)

    def run():
        try:
            result.put((True, socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
        except OSError as exc:
            result.put((False, exc))
        finally:
            _dns_slots.release()

    Thread(target=run, daemon=True).start()
    try:
        ok, value = result.get(timeout=max(0, deadline - time.monotonic()))
    except Empty:
        raise TimeoutError("DNS timed out") from None
    if not ok:
        raise value
    return value


def resolve_public(url, allowed_hosts, resolver=socket.getaddrinfo, timeout=5):
    if len(url) > 2000 or any(c.isspace() or ord(c) < 32 for c in url):
        raise UnsafeURL("Invalid URL")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        if (parts.scheme != "https" or not host or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or host not in allowed_hosts or parts.fragment):
            raise UnsafeURL("URL is not allowed")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise UnsafeURL("IP literals are not allowed")
        entries = (bounded_dns(host, timeout) if resolver is socket.getaddrinfo
                   else resolver(host, 443, type=socket.SOCK_STREAM))
        addresses = {entry[4][0] for entry in entries}
        if not addresses:
            raise UnsafeURL("No addresses")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "ipv4_mapped", None):
                raise UnsafeURL("Non-public address")
        return host, sorted(addresses)[0], (parts.path or "/") + ("?" + parts.query if parts.query else "")
    except (ValueError, UnicodeError, OSError) as exc:
        raise UnsafeURL("URL cannot be resolved safely") from exc


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def transport(host, address, path, timeout, max_bytes):
    deadline = time.monotonic() + timeout
    conn = PinnedHTTPS(host, address, timeout)
    try:
        conn.request("GET", path, headers={"Accept": "text/plain, text/html", "Accept-Encoding": "identity",
                                          "User-Agent": "ReaderAssistant/1"})
        response = conn.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders()}
        if headers.get("content-encoding", "identity").lower() != "identity":
            raise UnsafeURL("Compressed responses are not accepted")
        body = bytearray()
        while len(body) <= max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Response timed out")
            sock = getattr(getattr(response.fp, "raw", None), "_sock", None)
            if sock is not None:
                sock.settimeout(remaining)
            chunk = response.read1(min(8192, max_bytes + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
        return response.status, headers, bytes(body)
    finally:
        conn.close()


def fetch_url(url, allowed_hosts, *, resolver=socket.getaddrinfo, send=transport,
              timeout=5, max_bytes=65536, max_redirects=3):
    """Caller must obtain separate consent and supply an exact host allowlist."""
    deadline = time.monotonic() + timeout
    for step in range(max_redirects + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request timed out")
        host, address, path = resolve_public(url, allowed_hosts, resolver, remaining)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request timed out")
        status, headers, body = send(host, address, path, remaining, max_bytes)
        if time.monotonic() > deadline:
            raise TimeoutError("Request timed out")
        if len(body) > max_bytes:
            raise UnsafeURL("Response too large")
        if status in (301, 302, 303, 307, 308):
            if step == max_redirects or not headers.get("location"):
                raise UnsafeURL("Redirect limit reached")
            url = urljoin(url, headers["location"])
            continue
        if status != 200 or headers.get("content-type", "").split(";")[0].strip().lower() not in ("text/plain", "text/html"):
            raise UnsafeURL("Unsupported response")
        return url, body
    raise UnsafeURL("Redirect limit reached")
