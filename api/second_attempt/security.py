"""Secrets, cookies, CSRF, and the ASGI layers every response passes through."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import secrets
import time
import traceback
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import timedelta
from weakref import WeakValueDictionary

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Settings
from .contracts import ApiError
from .errors import AppError, HevyKeyLost

log = logging.getLogger(__name__)
SESSION_COOKIE = "sa_session"
STATE_COOKIE = "sa_oauth_state"
AI_COOKIE = "sa_ai_request"          # which request of an AI app this browser started
SESSION_LIFETIME = timedelta(days=30)
DEMO_LIFETIME = timedelta(hours=24)
AI_REQUEST_LIFETIME = timedelta(minutes=10)
STATE_LIFETIME_S = 600              # Hevy's authorization code also expires after 10 minutes

ANALYSES_PATH, UPLOAD_PATH = "/api/analyses", "/api/analyses/upload"
JSON_BODY_LIMIT = 1_000_000
# 7200 frames is the contract's maximum; about 5 kB of JSON per frame with both pose arrays.
TRACKED_SET_LIMIT = 40_000_000
MULTIPART_OVERHEAD = 1_000_000
AI_BODY_LIMITS = {"/authorize": 64_000, "/token": 64_000, "/register": 64_000, "/revoke": 64_000, "/mcp": 256_000}
# How long a body may take: this much, plus the time it needs at a speed that every usable phone connection reaches.
# So a tracked set of 40 MB gets over an hour, and a request that only pretends to send something half a minute.
BODY_GRACE_S, BODY_MIN_SPEED, BODY_PAUSE_S = 30, 10_000, 60

# Claude and ChatGPT may open the sign-in in a popup. The stricter policy would cut the popup's tie to their page.
POPUP_PATHS = {"/authorize", "/connect-ai", "/api/auth/hevy/start", "/api/auth/hevy/callback"}
KNOWN_REGISTER = "/register for Claude and ChatGPT"      # the name of their own limit
AI_PATHS = {"/authorize", "/token", "/register", "/revoke", "/mcp"}         # answers with tokens or user data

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


def cookie_name(name: str, secure: bool) -> str:
    """With the __Host- prefix, browsers refuse a cookie of this name set by a sibling subdomain or over http."""
    return f"__Host-{name}" if secure else name


class Signer:
    """Keyed hashes for session ids, CSRF tokens, the OAuth state cookie, and what AI apps are given."""

    def __init__(self, settings: Settings):
        self._key = settings.effective_session_secret.encode()

    def _mac(self, purpose: str, value: str) -> str:
        return hmac.new(self._key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()

    def session_hash(self, token: str) -> str:
        return self._mac("session", token)

    def ai_hash(self, purpose: str, value: str) -> str:
        """The purpose is part of the hash, so a refresh token cannot be used as an access token."""
        return self._mac(f"ai-{purpose}", value)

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
    """Encrypts with the newest key and still opens what older keys sealed, so a key can be rotated."""

    def __init__(self, settings: Settings):
        self._fernet = MultiFernet([Fernet(key) for key in settings.token_keys])

    def seal(self, token: str) -> str:
        return self._fernet.encrypt(token.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken:
            raise HevyKeyLost from None

    def reseal(self, sealed: str) -> str:
        return self.seal(self.open(sealed))


def webhook_signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(expected.encode(), (header or "").encode())


def from_own_site(headers: Headers, settings: Settings) -> bool:
    """For the two sign-in routes, which run before there is a session to tie a CSRF token to."""
    if site := headers.get("sec-fetch-site"):
        return site in {"same-origin", "none"}
    # Browsers without Fetch Metadata. In development the page may come from another port, so nothing to compare.
    origin = headers.get("origin")
    return origin is None or not settings.secure_cookies or origin == settings.public_url.rstrip("/")


def client_address(request: HTTPConnection, trusted_proxies: int) -> str:
    """The address our outermost own proxy saw. Entries further left are whatever the client sent."""
    hops = [hop.strip() for value in request.headers.getlist("x-forwarded-for") for hop in value.split(",")]
    address = request.client.host if request.client else "unknown"
    if trusted_proxies and hops:
        address = hops[-min(trusted_proxies, len(hops))]
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address[:64]
    if parsed.version == 6:
        if parsed.ipv4_mapped:      # how a server that listens on both kinds sees an IPv4 client
            return str(parsed.ipv4_mapped)
        # One IPv6 customer holds at least a /64, so single addresses mean nothing.
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


class Quota:
    """Sliding window per key. In memory: it slows abuse down, it is not an account limit."""
    MAX_KEYS = 10_000

    def __init__(self, limit: int, window_s: float):
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if key not in self._hits and len(self._hits) >= self.MAX_KEYS:
            del self._hits[next(iter(self._hits))]
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


class UserSlots:
    """Lets one user run a few requests at a time. The rest wait, without a thread or a database connection."""

    def __init__(self, per_user: int):
        self._per_user = per_user
        self._slots: WeakValueDictionary[str, asyncio.Semaphore] = WeakValueDictionary()

    def __call__(self, user_id: str) -> asyncio.Semaphore:
        return self._slots.setdefault(user_id, asyncio.Semaphore(self._per_user))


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
                if scope["path"] in POPUP_PATHS:
                    headers["Cross-Origin-Opener-Policy"] = "unsafe-none"
                if scope["path"] in AI_PATHS:
                    headers["Cache-Control"] = "no-store"
                elif scope["path"].startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


class ErrorBoundary:
    """Answers unexpected errors, and logs where they happened but not their text, which can quote user data."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def tracking(message: Message) -> None:
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking)
        except Exception as error:
            log.error("Unhandled error in %s %r\n%s", scope["method"], scope["path"], _where(error))
            if started:     # too late for another answer; the server closes the connection
                raise RuntimeError("The response was cut short by the error logged above.") from None
            body = ApiError(code="internal", message="Something went wrong on our side. Try again.")
            await JSONResponse(body.model_dump(), 500)(scope, receive, send)


def _where(error: BaseException | None) -> str:
    parts = []
    while error:
        parts.append(f"{type(error).__name__}\n{''.join(traceback.format_tb(error.__traceback__))}")
        error = error.__cause__ or error.__context__
    return "caused by ".join(parts)


class BodyLimit:
    """How large a body may be and how long it may take. `admit` runs before a large one is read: without it anyone
    could make us receive and parse one."""

    def __init__(self, app: ASGIApp, max_upload_mb: int, admit: Callable[[Request], Awaitable[None]]):
        self.app, self.admit = app, admit
        self.limits = {ANALYSES_PATH: TRACKED_SET_LIMIT,
                       UPLOAD_PATH: max_upload_mb * 1_000_000 + MULTIPART_OVERHEAD}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = AI_BODY_LIMITS.get(scope["path"], JSON_BODY_LIMIT)
        if scope["method"] == "POST" and scope["path"] in self.limits:
            try:
                await self.admit(Request(scope))
            except AppError as error:
                refusal = ApiError(code=error.code, message=error.message)
                return await JSONResponse(refusal.model_dump(), error.status)(scope, receive, send)
            limit = self.limits[scope["path"]]
        declared = Headers(scope=scope).get("content-length", "0")
        received, begun, complete = 0, None, False

        async def limited() -> Message:
            nonlocal received, begun, complete
            if complete:            # the app now waits for the client to hang up, which may take as long as it likes
                return await receive()
            begun = begun or time.monotonic()
            left = begun + BODY_GRACE_S + received / BODY_MIN_SPEED - time.monotonic()
            try:
                async with asyncio.timeout(min(left, BODY_PAUSE_S)):
                    message = await receive()
            except TimeoutError:
                raise HTTPException(408, "This took too long to arrive. Try again.", {"Connection": "close"}) from None
            received += len(message.get("body", b""))
            complete = not message.get("more_body", False)
            if received > limit or (declared.isdigit() and int(declared) > limit):
                raise HTTPException(413, "This upload is too large.")
            return message

        await self.app(scope, limited, send)
