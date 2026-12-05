"""Sample merchant webhook receiver for the M3 e2e stack (test-only, never deployed).

Stdlib only. It verifies `DirectUPI-Signature` the way the SDKs do (docs/04 §4): any `v1` matching
any known secret, |now - t| <= 300 s, constant-time compare. The e2e test teaches it the endpoint
secret with `POST /_test/secrets` and reads what arrived with `GET /_test/received`. It is
reachable inside the compose network and on one 127.0.0.1 port only.

    POST /hooks            the webhook receiver (200 if the signature is valid, 400 if not)
    POST /_test/secrets    {"secrets": ["whsec_..."]}
    POST /_test/reset      forget received events
    GET  /_test/received   [{"valid": bool, "event": {...}, "raw": "...", "received_at": int}]
    GET  /healthz
"""

import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOLERANCE_SECONDS = 300
MAX_BODY = 1_000_000

_lock = threading.Lock()
_secrets: list[str] = []
_received: list[dict[str, Any]] = []


def sign(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256
    ).hexdigest()


def parse_header(header: str) -> tuple[int, list[str]] | None:
    timestamp: int | None = None
    signatures: list[str] = []
    for item in header.split(","):
        key, sep, value = item.strip().partition("=")
        if not sep:
            return None
        if key == "t" and value.isascii() and value.isdigit():
            timestamp = int(value)
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify(
    header: str,
    body: bytes,
    secrets_to_try: list[str],
    now: int,
    tolerance: int = TOLERANCE_SECONDS,
) -> bool:
    parsed = parse_header(header)
    if parsed is None:
        return False
    timestamp, signatures = parsed
    if abs(now - timestamp) > tolerance:
        return False
    ok = False
    for secret in secrets_to_try:
        expected = sign(secret, timestamp, body)
        for candidate in signatures:
            ok |= hmac.compare_digest(expected, candidate)
    return ok


class Handler(BaseHTTPRequestHandler):
    server_version = "merchant-sample"

    def log_message(self, format: str, *args: Any) -> None:
        return  # no access log: bodies and headers stay out of container logs

    def _reply(self, status: int, payload: object) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._reply(413, {"error": "bad length"})
            return None
        return self.rfile.read(length)

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self._reply(200, {"ok": True})
        elif self.path == "/_test/received":
            with _lock:
                self._reply(200, list(_received))
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:
        body = self._body()
        if body is None:
            return
        if self.path == "/hooks":
            self._hook(body)
        elif self.path == "/_test/secrets":
            try:
                new = json.loads(body)["secrets"]
                if not isinstance(new, list) or not all(isinstance(s, str) for s in new):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                self._reply(400, {"error": "bad secrets"})
                return
            with _lock:
                _secrets[:] = new
            self._reply(200, {"ok": True})
        elif self.path == "/_test/reset":
            with _lock:
                _received.clear()
            self._reply(200, {"ok": True})
        else:
            self._reply(404, {"error": "not found"})

    def _hook(self, body: bytes) -> None:
        now = int(time.time())
        with _lock:
            known = list(_secrets)
        if not known:
            self._reply(503, {"error": "no secret configured"})  # the sender retries
            return
        valid = verify(self.headers.get("DirectUPI-Signature", ""), body, known, now)
        try:
            event: Any = json.loads(body)
        except ValueError:
            event = None
        with _lock:
            _received.append(
                {
                    "valid": valid,
                    "event": event,
                    "raw": body.decode("utf-8", "replace"),
                    "received_at": now,
                    "event_id_header": self.headers.get("DirectUPI-Event-Id"),
                }
            )
        self._reply(200 if valid else 400, {"received": valid})


def main() -> None:
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104 - container-only


if __name__ == "__main__":
    main()
