"""Dashboard login and API rate limits (ASGI middleware, safe for the SSE stream).

Login is off when QA_AUTH_PASSWORD is unset (local development). When it is set, every /api route
except /api/health and /api/auth/* needs a session cookie, which POST /api/auth/login issues for
the right password. The cookie is HttpOnly and SameSite=Strict, so the browser's EventSource sends
it to the live stream and page scripts cannot read it. A session is an expiry time signed with
HMAC; the signing key is random per process, so a backend restart signs everyone out.

Rate limits are per client IP and per minute, in memory: starting runs, uploading documents and
failed logins. Exceeding one returns HTTP 429 with Retry-After.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from typing import Any, Awaitable, Callable

COOKIE = "qa_session"
OPEN_PATHS = ("/api/health", "/api/auth/")


class Sessions:
    def __init__(self, password: str | None, hours: float):
        self.password, self.ttl = password, hours * 3600
        self._key = secrets.token_bytes(32)

    @property
    def required(self) -> bool:
        return bool(self.password)

    def check_password(self, given: str) -> bool:
        return bool(self.password) and hmac.compare_digest(given.encode(), self.password.encode())

    def issue(self, now: float | None = None) -> str:
        expiry = str(int((time.time() if now is None else now) + self.ttl))
        return f"{expiry}.{self._sign(expiry)}"

    def valid(self, token: str | None, now: float | None = None) -> bool:
        if not token or "." not in token:
            return False
        expiry, sig = token.split(".", 1)
        return (expiry.isdigit() and hmac.compare_digest(sig, self._sign(expiry))
                and int(expiry) > (time.time() if now is None else now))

    def _sign(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def allow(self, bucket: str, client: str, limit: int, now: float | None = None, window: float = 60) -> float:
        """0 when allowed (and counted), else the seconds until the next slot frees up."""
        if limit <= 0:
            return 0
        now = time.monotonic() if now is None else now
        q = self._hits[(bucket, client)]
        while q and q[0] <= now - window:
            q.popleft()
        if len(q) >= limit:
            return max(1.0, q[0] + window - now)
        q.append(now)
        return 0


def session_from_scope(scope: dict[str, Any]) -> str | None:
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            morsel = SimpleCookie(value.decode("latin-1")).get(COOKIE)
            if morsel:
                return morsel.value
    return None


async def _send_json(send: Callable[..., Awaitable[None]], status: int, body: dict[str, Any],
                     headers: list[tuple[bytes, bytes]] | None = None) -> None:
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
                            *(headers or [])]})
    await send({"type": "http.response.body", "body": data})


class GuardMiddleware:
    """Session check for /api and rate limits for the expensive or sensitive endpoints."""

    def __init__(self, app: Any, *, sessions: Sessions, limiter: RateLimiter, limits: dict[str, int]):
        self.app, self.sessions, self.limiter, self.limits = app, sessions, limiter, limits

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api"):
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        client = (scope.get("client") or ("?", 0))[0]

        if method == "POST":
            bucket = {"/api/runs": "runs", "/api/documents": "uploads"}.get(path)
            if bucket:
                wait = self.limiter.allow(bucket, client, self.limits.get(bucket, 0))
                if wait:
                    return await _send_json(send, 429, {"detail": f"Too many requests: limit is "
                                                        f"{self.limits[bucket]} per minute"},
                                            [(b"retry-after", str(int(wait)).encode())])

        if method == "OPTIONS" or not self.sessions.required or path.startswith(OPEN_PATHS):
            return await self.app(scope, receive, send)
        if not self.sessions.valid(session_from_scope(scope)):
            return await _send_json(send, 401, {"detail": "Sign in required"})
        return await self.app(scope, receive, send)


def session_cookie(token: str, max_age: int, secure: bool) -> str:
    parts = [f"{COOKIE}={token}", "Path=/api", "HttpOnly", "SameSite=Strict", f"Max-Age={max_age}"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)
