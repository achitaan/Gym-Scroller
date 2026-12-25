"""Secrets, cookies, CSRF, and the ASGI layers every response passes through."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import deque
from datetime import timedelta

from cryptography.fernet import Fernet
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Settings

SESSION_COOKIE = "sa_session"
STATE_COOKIE = "sa_oauth_state"
SESSION_LIFETIME = timedelta(days=30)
DEMO_LIFETIME = timedelta(hours=24)
STATE_LIFETIME_S = 600              # Hevy's authorization code also expires after 10 minutes

JSON_BODY_LIMIT = 1_000_000
# 7200 frames is the contract's maximum; about 5 kB of JSON per frame with both pose arrays.
TRACKED_SET_LIMIT = 40_000_000
MULTIPART_OVERHEAD = 1_000_000

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' blob: 'wasm-unsafe-eval'",
    "worker-src 'self' blob:",
    "connect-src 'self' blob: data:",
    "img-src 'self' data: blob: https://d2l9nsnmtah87f.cloudfront.net",
    "media-src 'self' blob:",
    "style-src 'self' 'unsafe-inline'",     # React and three.js set style attributes
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self' https://hevy.com",
    "frame-ancestors 'none'",
])


class Signer:
    """Keyed hashes for session ids, CSRF tokens and the OAuth state cookie."""

    def __init__(self, settings: Settings):
        self._key = settings.effective_session_secret.encode()

    def _mac(self, purpose: str, value: str) -> str:
        return hmac.new(self._key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()

    def session_hash(self, token: str) -> str:
        return self._mac("session", token)

    def csrf_token(self, session_token: str) -> str:
        return self._mac("csrf", session_token)

    def csrf_ok(self, session_token: str, header: str | None) -> bool:
        return hmac.compare_digest(self.csrf_token(session_token).encode(), (header or "").encode())

    def new_state(self, measurements: bool) -> tuple[str, str]:
        """Returns (state for the URL, cookie value). The cookie carries the consent choice."""
        state = secrets.token_urlsafe(32)
        payload = f"{state}.{int(measurements)}.{int(time.time()) + STATE_LIFETIME_S}"
        return state, f"{payload}.{self._mac('state', payload)}"

    def check_state(self, state: str | None, cookie: str | None) -> bool | None:
        """None when the state is not the one this browser started with, else the consent choice."""
        payload, _, mac = (cookie or "").rpartition(".")
        if not payload or not hmac.compare_digest(self._mac("state", payload).encode(), mac.encode()):
            return None
        expected, measurements, expires = payload.split(".")
        if int(expires) < time.time() or not hmac.compare_digest(expected.encode(), (state or "").encode()):
            return None
        return measurements == "1"


class TokenVault:
    def __init__(self, settings: Settings):
        self._fernet = Fernet(settings.effective_token_key)

    def seal(self, token: str) -> str:
        return self._fernet.encrypt(token.encode()).decode()

    def open(self, sealed: str) -> str:
        return self._fernet.decrypt(sealed.encode()).decode()


def webhook_signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(expected.encode(), (header or "").encode())


class IpQuota:
    """Per-address counter for demo creation. In memory: it slows abuse down, it is not an account limit."""
    MAX_ADDRESSES = 10_000

    def __init__(self, limit: int = 20, window_s: float = 3600):
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, deque[float]] = {}

    def allow(self, address: str) -> bool:
        now = time.monotonic()
        if len(self._hits) > self.MAX_ADDRESSES:
            self._hits = {a: h for a, h in self._hits.items() if h and h[-1] > now - self.window_s}
        hits = self._hits.setdefault(address, deque())
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


class SecurityHeaders:
    def __init__(self, app: ASGIApp, https: bool):
        self.app = app
        self.headers = {
            "Content-Security-Policy": CSP,
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Embedder-Policy": "credentialless",
            "Cross-Origin-Resource-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
        }
        if https:
            self.headers["Strict-Transport-Security"] = "max-age=31536000"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    headers[name] = value
                if scope["path"].startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimit:
    def __init__(self, app: ASGIApp, max_upload_mb: int):
        self.app = app
        self.limits = {"/api/analyses": TRACKED_SET_LIMIT,
                       "/api/analyses/upload": max_upload_mb * 1_000_000 + MULTIPART_OVERHEAD}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = self.limits.get(scope["path"], JSON_BODY_LIMIT)
        declared = Headers(scope=scope).get("content-length", "0")
        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit or (declared.isdigit() and int(declared) > limit):
                raise HTTPException(413, "This upload is too large.")
            return message

        await self.app(scope, limited, send)
