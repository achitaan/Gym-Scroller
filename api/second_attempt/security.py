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
from contextlib import suppress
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
SMALL_BODY_LIMIT = 64_000               # what anybody may send. More takes a signed-in user and a place in a Room
JSON_BODY_LIMIT = 1_000_000
# The longest clip the app reads is 3 minutes: about 12 poses a second of 5 kB each, and 30 bar positions of 0.1 kB.
TRACKED_SET_LIMIT = 16_000_000
MULTIPART_OVERHEAD = 1_000_000
AI_BODY_LIMITS = {"/authorize": 64_000, "/token": 64_000, "/register": 64_000, "/revoke": 64_000, "/mcp": 256_000}
# A body may fall behind this speed by so many seconds. A slow phone sends 50 kB a second, so its 3 MB get through in a
# minute, with pauses. One that trickles is cut off after 20 seconds, however much came before.
BODY_PATIENCE_S, BODY_MIN_SPEED = 20, 20_000
SILENT_S = 3                            # after this, a new upload of the same user replaces the one that went silent
LARGE_BODIES_AT_ONCE = 50_000_000       # bytes: 20 people who send 2.5 MB each
LONG_S = 20                             # an upload that takes longer gives way when somebody else finds no place
READ_AT_ONCE, TURN_S = 2, 10            # reading a set takes twenty times its size in memory, for about half a second
VIDEOS_AT_ONCE = 2                      # these wait on the disk, and one is tracked at a time

# Claude and ChatGPT may open the sign-in in a popup. The stricter policy would cut the popup's tie to their page.
POPUP_PATHS = {"/authorize", "/connect-ai", "/api/auth/hevy/start", "/api/auth/hevy/callback"}
TOO_LARGE = "This upload is too large."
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


def network_of(address: str) -> str:
    """Of what client_address returned: the block that one customer usually gets, IPv4 /24 or IPv6 /48."""
    try:
        block = ipaddress.ip_network(address, strict=False)
    except ValueError:
        return address
    return str(block.supernet(new_prefix=48 if block.version == 6 else 24))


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


class Upload:
    """A large body on its way in. It counts until it has been answered, because it stays in memory until then."""

    def __init__(self, room: Room, user_id: str, size: int, is_demo: bool):
        self._room, self.user_id, self.size, self.is_demo = room, user_id, size, is_demo
        self.waiting: asyncio.Timeout | None = None     # while the next part of the body is awaited
        self.began = self.heard = time.monotonic()
        self._has_turn = False

    @property
    def is_silent(self) -> bool:
        return self.waiting is not None and time.monotonic() - self.heard > SILENT_S

    def give_up(self) -> None:
        if self.waiting:
            self.waiting.reschedule(-1)

    async def turn(self) -> None:
        """Waits until few others are being read. Not for ever, because a turn could be held by one that is stuck."""
        with suppress(TimeoutError):
            async with asyncio.timeout(TURN_S):
                self._has_turn = await self._room.turns.acquire()

    def leave(self) -> None:
        if self._has_turn:
            self._room.turns.release()
        self._has_turn = False
        self._room.remove(self)


class Room:
    """Large bodies take memory before anything can be checked, so each user sends one at a time and all together no
    more than fits. Whoever finds no place hears it at once and tries again: nothing was lost, the page keeps the set.
    Anybody can open demo accounts, so those get half of the room and cannot shut out the others. Nor can a few who
    send slowly on purpose: when there is no place, those who have been sending for long give theirs up."""

    def __init__(self, capacity: int):
        self.capacity, self.turns = capacity, asyncio.Semaphore(READ_AT_ONCE)
        self._inside: dict[str, Upload] = {}

    def __len__(self) -> int:
        return len(self._inside)

    @property
    def uploads(self) -> list[Upload]:
        return list(self._inside.values())

    def enter(self, user_id: str, size: int, is_demo: bool) -> Upload:
        mine = self._inside.get(user_id)
        if mine and not mine.is_silent:
            raise AppError(429, "still_sending", "You are already sending something. Try again when it has arrived.")
        others = [u for u in self._inside.values() if u is not mine]
        leaving = [mine] if mine else []    # a phone that changed networks: its old connection is dead, unknown to us
        for slow in sorted(others, key=lambda u: u.began):
            if self._fits(others, size, is_demo):
                break
            helps = slow.is_demo or sum(u.size for u in others) + size > self.capacity
            if helps and slow.waiting and time.monotonic() - slow.began > LONG_S:
                others.remove(slow)
                leaving.append(slow)
        if not self._fits(others, size, is_demo):
            raise AppError(503, "busy", "Many people are sending something right now. Try again in a few seconds.")
        for upload in leaving:
            upload.give_up()
            self.remove(upload)
        self._inside[user_id] = Upload(self, user_id, size, is_demo)
        return self._inside[user_id]

    def _fits(self, others: list[Upload], size: int, is_demo: bool) -> bool:
        return (sum(u.size for u in others) + size <= self.capacity
                and (not is_demo or sum(u.size for u in others if u.is_demo) + size <= self.capacity // 2))

    def remove(self, upload: Upload) -> None:
        if self._inside.get(upload.user_id) is upload:
            del self._inside[upload.user_id]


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
    """How large a body may be and how long it may take. `admit` runs before a large one is read, and says who sends it:
    without it anyone could fill the memory."""

    def __init__(self, app: ASGIApp, max_upload_mb: int, admit: Callable[[Request, int], Awaitable[Upload]]):
        self.app, self.admit = app, admit
        self.large = {ANALYSES_PATH: TRACKED_SET_LIMIT,
                      UPLOAD_PATH: max_upload_mb * 1_000_000 + MULTIPART_OVERHEAD}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, length = scope["path"], Headers(scope=scope).get("content-length", "")
        declared = int(length) if length.isdecimal() and len(length) <= 18 else None
        is_large = scope["method"] == "POST" and path in self.large
        limit = self.large[path] if is_large else AI_BODY_LIMITS.get(path, JSON_BODY_LIMIT)
        upload = None
        try:
            if len(length) > 18 or (declared or 0) > limit:
                raise AppError(413, "http_413", TOO_LARGE)
            if is_large or path not in AI_BODY_LIMITS and (declared or 0) > SMALL_BODY_LIMIT:
                upload = await self.admit(Request(scope), limit if declared is None else declared)
            elif path not in AI_BODY_LIMITS:        # the length is not given, or small, and then it has to be true
                limit = SMALL_BODY_LIMIT
        except AppError as error:
            refusal = ApiError(code=error.code, message=error.message).model_dump()
            again = {"Retry-After": "5"} if error.status in (429, 503) else None
            return await JSONResponse(refusal, error.status, again)(scope, receive, send)
        received, patience, complete = 0, float(BODY_PATIENCE_S), False

        async def limited() -> Message:
            nonlocal received, patience, complete
            if complete:            # the app now waits for the client to hang up, which may take as long as it likes
                return await receive()
            begun = time.monotonic()
            try:
                async with asyncio.timeout(patience) as waiting:
                    if upload:
                        upload.waiting = waiting
                    message = await receive()
            except TimeoutError:
                raise HTTPException(408, "This took too long to arrive. Try again.", {"Connection": "close"}) from None
            finally:
                if upload:
                    upload.heard, upload.waiting = time.monotonic(), None
            now, size = time.monotonic(), len(message.get("body", b""))
            patience = min(BODY_PATIENCE_S, patience - (now - begun) + size / BODY_MIN_SPEED)
            received += size
            complete = not message.get("more_body", False)
            if received > limit:
                raise HTTPException(413, TOO_LARGE)
            if complete and upload and is_large:
                await upload.turn()
            return message

        async def answering(message: Message) -> None:
            if upload and message["type"] == "http.response.start":     # who reads slowly keeps nobody waiting
                upload.leave()
            await send(message)

        try:
            await self.app(scope, limited, answering)
        finally:
            if upload:
                upload.leave()
