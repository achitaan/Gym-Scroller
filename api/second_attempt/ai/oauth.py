"""Who may come in: OAuth 2.1 for the user's own AI apps. The MCP SDK speaks the protocol; this file decides and stores.

An app registers itself and sends the browser to `/authorize`. The user decides on `/connect-ai`. The app then trades
the code for tokens that work only for `settings.mcp_url`. Codes and tokens are random and kept only as keyed hashes.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import unicodedata
import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager, nullcontext, suppress
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

from fastapi import FastAPI
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import build_metadata, cors_middleware
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import DEFAULT_GRANT_TYPES, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers, QueryParams
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect, HTTPConnection, Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings
from ..contracts import AiKind, AiRequest
from ..errors import AppError, HevyKeyLost, NotSignedIn
from ..security import (
    AI_COOKIE,
    AI_REQUEST_LIFETIME,
    KNOWN_REGISTER,
    Quota,
    Signer,
    TokenVault,
    client_address,
    cookie_name,
    network_of,
)
from ..storage import room_for_client
from ..storage.models import AiClientRow, AiConnectionRow, AiRequestRow, AiTokenRow, User

if TYPE_CHECKING:       # routes import this file
    from ..routes.deps import Context, Services

log = logging.getLogger(__name__)
FILM, TRAINING = "film", "training"
SCOPES = [FILM, TRAINING]
# Where the apps they host take the code. Any other address on their hosts could be a page that passes it on. Claude
# documents claude.ai. The one on claude.com is here because others register both and the host is Anthropic's.
CALLBACKS: dict[AiKind, re.Pattern[str]] = {
    "claude": re.compile(r"https://claude\.(ai|com)/api/mcp/auth_callback"),
    "chatgpt": re.compile(
        r"https://chatgpt\.com/(connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]{1,200})")}
VENDOR_HOSTS = ("claude.ai", "claude.com", "chatgpt.com", "openai.com")
LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}

CODE_LIFETIME = timedelta(minutes=2)
ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=60)
RETRY = timedelta(seconds=60)           # an app that lost the answer to a refresh asks again with the same token
MAX_RETRIES, MAX_SPENT = 5, 200         # spent refresh tokens are kept to notice when one comes back
SEEN_EVERY = timedelta(minutes=1)
MAX_CONNECTIONS = 10
NAMES: dict[AiKind, str] = {"claude": "Claude", "chatgpt": "ChatGPT"}
MAX_REDIRECT_URIS, MAX_URIS_LENGTH, MAX_HOST_LENGTH, MAX_NAME_LENGTH, MAX_STATE_LENGTH = 10, 2000, 253, 80, 2000
# Letters and signs that show nothing: Hangul fillers, the empty Braille cell, joiners, variation selectors.
BLANK = re.compile("[\u115f\u1160\u3164\uffa0\u17b4\u17b5\u2800\ufffc\u034f\u180b-\u180f\ufe00-\ufe0f"
                   "\U0001d159\U000e0100-\U000e01ef]")
ALIKE = ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC")        # alphabets with letters that look alike
CLIENT_ID = re.compile(r"[0-9a-f-]{36}")
S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_network: ContextVar[str] = ContextVar("network", default="")       # where the app that registers right now comes from


def issuer(settings: Settings) -> str:
    """In the one spelling our metadata uses, because clients compare it letter by letter."""
    return str(AnyUrl(settings.public_url)).rstrip("/")


def consent_url(settings: Settings, request_id: str) -> str:
    return f"{issuer(settings)}/connect-ai?request={request_id}"


def auth_settings(settings: Settings) -> AuthSettings:
    """Pass this as `auth=` to MCPServer, next to `auth_server_provider=provider`."""
    return AuthSettings(
        issuer_url=issuer(settings), resource_server_url=settings.mcp_url, validate_token_resource=True,
        required_scopes=[FILM], scopes_supported=SCOPES, revocation_options=RevocationOptions(enabled=True),
        # Apps register themselves. The newer way, where the client id is a URL we fetch, would let strangers send
        # requests from this server.
        client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES))


# ---------- what may be shared with whom ----------
def kind_of(redirect_uri: str) -> AiKind:
    """From the one thing an app cannot make up: where the code goes."""
    return next((kind for kind, callback in CALLBACKS.items() if callback.fullmatch(redirect_uri)), "other")


def may_get_training(settings: Settings, user: User, kind: str) -> bool:
    """A demo lifter is made up, so nothing of Hevy's is in it."""
    return user.is_demo or kind in settings.ai_training_kinds


def training_blocked(settings: Settings, user: User, kind: str) -> str | None:
    if may_get_training(settings, user, kind):
        return None
    if kind == "chatgpt":
        return ("ChatGPT may use app data to improve its models unless you turn that off, and Hevy does not allow "
                "that. Until Hevy approves it, ChatGPT gets your filmed sets only.")
    return ("Hevy allows sharing training data only with AI apps that do not reuse it, and we cannot check that for "
            "this app. It gets your filmed sets only.")


# ---------- registration ----------
def _without_port(uri: AnyUrl) -> tuple[str | None, ...]:
    return uri.scheme, uri.username, uri.password, uri.host, uri.path or "/", uri.query, uri.fragment


class Client(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        """Programs on the user's own computer listen on any free port, a new one each time (RFC 8252, 7.3)."""
        if redirect_uri is not None and redirect_uri.host in LOOPBACK:
            if any(_without_port(redirect_uri) == _without_port(known) for known in self.redirect_uris or []):
                return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def _uri_problem(uri: AnyUrl) -> str | None:
    if not uri.host or not (uri.scheme == "https" or (uri.scheme == "http" and uri.host in LOOPBACK)):
        return "A redirect URI must start with https://, or with http:// on localhost."
    if uri.username is not None or uri.password is not None or uri.fragment is not None:
        return "A redirect URI must not contain a user name, a password or a fragment."
    if len(uri.host) > MAX_HOST_LENGTH:
        return "A redirect URI is too long."
    host = uri.host.rstrip(".")
    if kind_of(str(uri)) == "other" and any(host == own or host.endswith(f".{own}") for own in VENDOR_HOSTS):
        return f"This redirect URI is on {host}, but it is not the address that Claude or ChatGPT documents for apps."
    return None


def _clean_name(name: str | None) -> str:
    """What the user can see and read as it is meant. Control and direction characters, letters that look empty and
    heaps of accents could make our pages say something else, and a word of two alphabets only looks like another."""
    seen, marks = "", 0
    for c in BLANK.sub("", unicodedata.normalize("NFKC", (name or "")[:1000])):
        kind = unicodedata.category(c)[0]
        marks = marks + 1 if kind == "M" else 0
        if c.isspace() or kind != "C" and marks <= 2:
            seen += " " if c.isspace() else c
    words = seen.split()
    mixed = any(len({unicodedata.name(c, "").split(" ")[0] for c in word}.intersection(ALIKE)) > 1 for word in words)
    clean = " ".join(words)[:MAX_NAME_LENGTH].strip()
    return clean if any(map(str.isalnum, clean)) and not mixed else "Unnamed app"


def _known_as(name: str, kind: AiKind, host: str) -> str:
    """What the app is called wherever it is not on its own consent page. The name is its own claim, so it never stands
    alone: with its address, "Second Attempt" or "Claude" from elsewhere cannot pass for us or for the real one."""
    if kind != "other":
        return NAMES[kind]
    where = "this computer" if host in LOOPBACK else host if len(host) <= 100 else f"...{host[-100:]}"
    return f"{name} ({where})"


# ---------- provider ----------
class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self, services: Services):
        self._settings, self._sessions, self._signer = services.settings, services.sessions, services.signer
        self._vault = TokenVault(services.settings)

    async def get_client(self, client_id: str) -> Client | None:
        if not CLIENT_ID.fullmatch(client_id):
            return None
        async with self._sessions() as db:
            sealed = await db.scalar(select(AiClientRow.doc).where(AiClientRow.id == client_id))
        try:
            return Client.model_validate_json(self._vault.open(sealed)) if sealed else None
        except HevyKeyLost:         # an unknown client is told to register again, which is what it has to do
            return None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = client_info.redirect_uris or []
        problem = next(filter(None, map(_uri_problem, uris)), None)
        if len(uris) > MAX_REDIRECT_URIS or sum(len(str(uri)) for uri in uris) > MAX_URIS_LENGTH:
            problem = (f"At most {MAX_REDIRECT_URIS} redirect URIs are allowed, with {MAX_URIS_LENGTH} characters "
                       "together.")
        if problem:
            raise RegistrationError("invalid_redirect_uri", problem)
        # Only what we use is kept, and the app reads in our answer what that is.
        kept = Client(
            client_id=client_info.client_id, client_secret=client_info.client_secret,
            client_id_issued_at=client_info.client_id_issued_at, redirect_uris=uris, scope=client_info.scope,
            client_secret_expires_at=client_info.client_secret_expires_at, grant_types=DEFAULT_GRANT_TYPES,
            client_name=_clean_name(client_info.client_name), application_type=client_info.application_type,
            token_endpoint_auth_method=client_info.token_endpoint_auth_method)
        for name in type(client_info).model_fields:
            setattr(client_info, name, getattr(kept, name))
        now, network = datetime.now(UTC), self._signer.ai_hash("network", _network.get())
        async with self._sessions() as db:
            if not await room_for_client(db, network, now):
                raise RegistrationError("invalid_client_metadata", "Too many apps were registered from this network. "
                                                                   "Try again in ten minutes.")
            db.add(AiClientRow(id=kept.client_id, doc=self._vault.seal(kept.model_dump_json(exclude_none=True)),
                               network=network, created_at=now))
            await db.commit()

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource is not None and params.resource not in {
                self._settings.mcp_url, f"{issuer(self._settings)}/mcp"}:
            raise AuthorizeError("invalid_target", f"The only resource here is {self._settings.mcp_url}")
        if not S256_CHALLENGE.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge is not a SHA-256 challenge")
        if len(params.state or "") > MAX_STATE_LENGTH:
            raise AuthorizeError("invalid_request", "state is too long")
        asked = params.scopes or (client.scope or "").split()   # an app that names none wants whatever it may have
        request_id = secrets.token_urlsafe(32)
        async with self._sessions() as db:
            db.add(AiRequestRow(
                id_hash=self._signer.ai_hash("request", request_id), client_id=client.client_id,
                expires_at=datetime.now(UTC) + AI_REQUEST_LIFETIME, doc={
                    "app_name": _clean_name(client.client_name), "state": params.state,
                    "code_challenge": params.code_challenge,
                    "scopes": [scope for scope in SCOPES if scope in asked],
                    "redirect_uri": str(params.redirect_uri),
                    "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly}))
            await db.commit()
        return consent_url(self._settings, request_id)

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        async with self._sessions() as db:
            found = await self._load(db, "code", authorization_code)
        if found is None or found[1].client_id != client.client_id:
            return None
        token, connection, _ = found
        return AuthorizationCode(
            code=authorization_code, client_id=connection.client_id, subject=connection.user_id,
            resource=self._settings.mcp_url, expires_at=token.expires_at.timestamp(), **token.doc)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        # The SDK has checked the PKCE verifier by now, so somebody who only saw the code cannot end the connection.
        return await self._redeem("code", authorization_code.code, authorization_code.subject,
                                  authorization_code.scopes)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        async with self._sessions() as db:
            found = await self._load(db, "refresh", refresh_token)
        if found is None or found[1].client_id != client.client_id:
            return None
        token, connection, _ = found
        return RefreshToken(token=refresh_token, client_id=connection.client_id, scopes=token.doc["scopes"],
                            expires_at=int(token.expires_at.timestamp()), resource=self._settings.mcp_url,
                            subject=connection.user_id)

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        return await self._redeem("refresh", refresh_token.token, refresh_token.subject, scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        now = datetime.now(UTC)
        async with self._sessions() as db:
            found = await self._load(db, "access", token)
            if found is None:
                return None
            row, connection, user = found
            if connection.last_used_at is None or now - connection.last_used_at > SEEN_EVERY:
                await db.execute(update(AiConnectionRow).where(AiConnectionRow.id == connection.id)
                                 .values(last_used_at=now))
            await db.commit()
        return AccessToken(
            token=token, client_id=connection.client_id, subject=connection.user_id, resource=self._settings.mcp_url,
            scopes=self._granted(connection, user, row.doc["scopes"]), expires_at=int(row.expires_at.timestamp()),
            claims={"connection_id": connection.id, "app_name": connection.app_name, "kind": connection.kind})

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        purpose = "access" if isinstance(token, AccessToken) else "refresh"
        async with self._sessions() as db:
            if found := await self._load(db, purpose, token.token):
                await drop_connection(db, found[1].user_id, found[1].id)
                await db.commit()

    # ---------- helpers ----------
    async def _load(self, db: AsyncSession, purpose: str, token: str,
                    lock: bool = False) -> tuple[AiTokenRow, AiConnectionRow, User] | None:
        """A demo lifter ends on time, not when the purge comes by."""
        now = datetime.now(UTC)
        query = (select(AiTokenRow, AiConnectionRow, User)
                 .join(AiConnectionRow, AiConnectionRow.id == AiTokenRow.connection_id)
                 .join(User, User.id == AiConnectionRow.user_id)
                 .where(AiTokenRow.token_hash == self._signer.ai_hash(purpose, token), AiTokenRow.expires_at > now,
                        or_(User.expires_at.is_(None), User.expires_at > now)))
        if lock:
            query = query.with_for_update(of=AiConnectionRow)
        row = (await db.execute(query)).first()
        return tuple(row) if row else None

    def _granted(self, connection: AiConnectionRow, user: User, asked: list[str]) -> list[str]:
        """Checked on every use, because the server's policy can change after the user agreed."""
        training = (TRAINING in asked and connection.shares_training
                    and may_get_training(self._settings, user, connection.kind))
        return SCOPES if training else [FILM]

    async def _redeem(self, purpose: str, token: str, user_id: str | None, scopes: list[str]) -> OAuthToken:
        """Codes and refresh tokens work once. A second use means that somebody has a copy, so the connection ends.

        An app may lose the answer to a refresh, or refresh twice at the same moment. So within a minute the same token
        gives another pair. The first of these pairs to be refreshed is the one that lives on, and whoever comes with
        another one later is taken for a thief, or is the app that a thief was faster than. Either way it ends."""
        now, spent = datetime.now(UTC), self._signer.ai_hash(purpose, token)
        async with self._sessions() as db:
            await _hold_user(db, user_id)
            found = await self._load(db, purpose, token, lock=True)
            if found is None:
                raise TokenError("invalid_grant", "This token no longer works.")
            row, connection, user = found
            claimed = await db.execute(update(AiTokenRow).values(used_at=now)
                                       .where(AiTokenRow.token_hash == spent, AiTokenRow.used_at.is_(None))
                                       .execution_options(synchronize_session=False))
            mine = list(await db.scalars(select(AiTokenRow).order_by(AiTokenRow.expires_at).where(
                AiTokenRow.connection_id == connection.id, AiTokenRow.purpose == "refresh")))
            if claimed.rowcount:
                for rival in mine:
                    if rival.used_at is None and rival.token_hash != spent:
                        rival.used_at = now - 2 * RETRY
                for old in [t for t in mine if t.used_at][:-MAX_SPENT]:
                    await db.delete(old)
            else:
                used_at = await db.scalar(select(AiTokenRow.used_at).where(AiTokenRow.token_hash == spent))
                if used_at is None:         # deleted while this waited for the lock
                    raise TokenError("invalid_grant", "This token no longer works.")
                given = [t for t in mine if t.doc.get("from") == spent]
                if purpose == "code" or now - used_at > RETRY or any(t.used_at for t in given):
                    await drop_connection(db, connection.user_id, connection.id)
                    await db.commit()
                    raise TokenError("invalid_grant", "This token was used before, so the connection was ended.")
                if len(given) >= MAX_RETRIES:
                    raise TokenError("invalid_grant", "This token was used too often. Use the newest one.")
            granted = self._granted(connection, user, scopes)
            answer = OAuthToken(
                access_token=_issue(db, self._signer, connection, "access", ACCESS_LIFETIME, {"scopes": granted}),
                refresh_token=_issue(db, self._signer, connection, "refresh", REFRESH_LIFETIME,
                                     {"scopes": row.doc["scopes"], "from": spent}),
                expires_in=int(ACCESS_LIFETIME.total_seconds()), scope=" ".join(granted))
            await db.commit()
            return answer


def _issue(db: AsyncSession, signer: Signer, connection: AiConnectionRow, purpose: str, lifetime: timedelta,
           doc: dict[str, Any]) -> str:
    token = secrets.token_urlsafe(32)
    db.add(AiTokenRow(token_hash=signer.ai_hash(purpose, token), user_id=connection.user_id,
                      connection_id=connection.id, purpose=purpose, doc=doc, expires_at=datetime.now(UTC) + lifetime))
    return token


async def _hold_user(db: AsyncSession, user_id: str | None, alone: bool = False) -> bool:
    """Locks in the order in which deleting a user does. In another order PostgreSQL would have to break a deadlock.
    `alone` also keeps out others who hold the user alone."""
    held = select(User.id).where(User.id == user_id).with_for_update(read=not alone, key_share=True)
    return await db.scalar(held) is not None


async def drop_connection(db: AsyncSession, user_id: str, connection_id: str) -> bool:
    """Its tokens go with it. The app remembers its registration, so that counts as new and stays another week."""
    client_id = await db.scalar(
        delete(AiConnectionRow).where(AiConnectionRow.user_id == user_id, AiConnectionRow.id == connection_id)
        .returning(AiConnectionRow.client_id))
    if client_id:
        await db.execute(update(AiClientRow).where(AiClientRow.id == client_id).values(created_at=datetime.now(UTC)))
    return client_id is not None


# ---------- the user's decision ----------
async def open_request(db: AsyncSession, signer: Signer, request_id: str | None) -> AiRequestRow | None:
    row = await db.get(AiRequestRow, signer.ai_hash("request", request_id or ""))
    return row if row and row.expires_at > datetime.now(UTC) else None


def _host(row: AiRequestRow) -> str:
    return AnyUrl(row.doc["redirect_uri"]).host or ""


def describe(ctx: Context, request_id: str, row: AiRequestRow) -> AiRequest:
    host, kind = _host(row), kind_of(row.doc["redirect_uri"])
    asks_training = TRAINING in row.doc["scopes"]
    return AiRequest(
        id=request_id, app_name=row.doc["app_name"], kind=kind, returns_to=host, on_this_computer=host in LOOPBACK,
        asks_training=asks_training, expires_at=row.expires_at,
        training_blocked=training_blocked(ctx.services.settings, ctx.user, kind) if asks_training else None)


async def _close(ctx: Context, row: AiRequestRow) -> None:
    """Of two clicks at the same moment, one gets here first and the other finds nothing."""
    closed = await ctx.db.execute(delete(AiRequestRow).where(AiRequestRow.id_hash == row.id_hash)
                                  .execution_options(synchronize_session=False))
    if not closed.rowcount:
        raise request_gone()


def request_gone() -> AppError:
    return AppError(404, "not_found", "This request has expired or was started in another browser. Go back to your AI "
                                      "app and connect again from there.")


async def approve(ctx: Context, row: AiRequestRow, share_training: bool) -> str:
    """Returns the address in the app where the browser goes next, with the code in it."""
    db, settings, doc = ctx.db, ctx.services.settings, row.doc
    kind = kind_of(doc["redirect_uri"])
    blocked = training_blocked(settings, ctx.user, kind)
    if share_training and blocked:
        raise AppError(403, "training_blocked", blocked)
    if not await _hold_user(db, ctx.user.id, alone=True):       # two requests of one app at once: the later one wins
        raise NotSignedIn
    await _close(ctx, row)
    mine = AiConnectionRow.user_id == ctx.user.id
    await db.execute(delete(AiConnectionRow).where(mine, AiConnectionRow.client_id == row.client_id))
    if (await db.scalar(select(func.count()).select_from(AiConnectionRow).where(mine)) or 0) >= MAX_CONNECTIONS:
        raise AppError(409, "too_many_ai_apps", f"You have connected {MAX_CONNECTIONS} AI apps, which is the most we "
                                                "allow. Disconnect one, then try again.")
    training, host = share_training and TRAINING in doc["scopes"], _host(row)
    connection = AiConnectionRow(
        id=str(uuid.uuid4()), user_id=ctx.user.id, client_id=row.client_id, kind=kind, returns_to=host,
        app_name=_known_as(doc["app_name"], kind, host), shares_training=training, created_at=datetime.now(UTC))
    db.add(connection)
    try:
        await db.flush()
    except IntegrityError:          # its registration was removed at this moment, or another connection of it got in
        raise request_gone() from None
    # Where it came from mattered only to keep strangers in check. Now it would tell where the user was.
    await db.execute(update(AiClientRow).where(AiClientRow.id == row.client_id).values(network=""))
    code = _issue(db, ctx.services.signer, connection, "code", CODE_LIFETIME, {
        "scopes": SCOPES if training else [FILM],
        **{key: doc[key] for key in ("code_challenge", "redirect_uri", "redirect_uri_provided_explicitly")}})
    await db.commit()
    return construct_redirect_uri(doc["redirect_uri"], code=code, state=doc["state"], iss=issuer(settings))


async def deny(ctx: Context, row: AiRequestRow) -> str:
    await _close(ctx, row)
    await ctx.db.commit()
    return construct_redirect_uri(row.doc["redirect_uri"], error="access_denied", state=row.doc["state"],
                                  iss=issuer(ctx.services.settings))


# ---------- HTTP ----------
def _refused(why: str | None, error: str | None = None, status: int = 400,
             headers: Mapping[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": error or "invalid_request",
                         "error_description": why or "This is not a request to connect an app."}, status, headers)


def _too_many(quota: Quota) -> JSONResponse:
    return _refused("Too many requests. Try again later.", "too_many_requests", 429,
                    {"Retry-After": str(int(quota.window_s))})


async def _read_body(scope: Scope, receive: Receive) -> tuple[bytes, Receive]:
    """The body, and a way for the next reader to get it again."""
    body = await Request(scope, receive).body()
    again: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

    async def replay() -> Message:
        return again.pop() if again else await receive()
    return body, replay


def _for_claude_or_chatgpt(registration: bytes) -> bool:
    """Whether every code of this app would go to one of the two."""
    try:
        addresses = json.loads(registration)["redirect_uris"]
        return bool(addresses) and all(kind_of(address) != "other" for address in addresses)
    except (ValueError, TypeError, KeyError, RecursionError):       # the SDK says what is wrong with it
        return False


class FrontDoor:
    """Before the SDK's endpoints: limits per address, and whatever the browser of the user gets to see."""

    def __init__(self, app: ASGIApp, services: Services):
        self.app, self.services, self.provider = app, services, Provider(services)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path, quotas = scope["path"], self.services.address_quotas
        address = client_address(HTTPConnection(scope), self.services.settings.trusted_proxies)
        if path == "/authorize":
            return await (await self._authorize(scope, receive, address))(scope, receive, send)
        name = path
        _network.set(network_of(address))
        with suppress(ClientDisconnect):
            if path == "/register" and scope["method"] == "POST":
                body, receive = await _read_body(scope, receive)
                if _for_claude_or_chatgpt(body):
                    name = KNOWN_REGISTER
            if name in quotas and scope["method"] != "OPTIONS" and not quotas[name].allow(address):
                return await _too_many(quotas[name])(scope, receive, send)
            await self.app(scope, receive, send)

    async def _authorize(self, scope: Scope, receive: Receive, address: str) -> Response:
        """To the consent page or, when something is wrong, to our own page about that. The SDK would send the browser
        to the app with the error, but anyone can register an app: our address would then lead wherever they like."""
        quota = self.services.address_quotas["/authorize"]
        if not quota.allow(address):
            return self._problem(scope, "too_many", _too_many(quota))
        settings, target, body = self.services.settings, "", b""

        async def keep(message: Message) -> None:
            nonlocal target, body
            if message["type"] == "http.response.start":
                target = Headers(raw=message["headers"]).get("location", "")
            body += message.get("body", b"")

        if scope["method"] == "GET":
            await self.app(scope, receive, keep)
        consent = consent_url(settings, "")
        if target.startswith(consent):
            # Ties the request to this browser. Without the cookie, somebody could send a victim the link to the consent
            # page of a request of their own and wait for the click.
            answer, secure = RedirectResponse(target, 302), settings.secure_cookies
            answer.set_cookie(cookie_name(AI_COOKIE, secure), target.removeprefix(consent), httponly=True, path="/",
                              max_age=int(AI_REQUEST_LIFETIME.total_seconds()), secure=secure, samesite="lax")
            return answer
        client_id = QueryParams(scope["query_string"]).get("client_id")
        if client_id and await self.provider.get_client(client_id) is None:
            return self._problem(scope, "unknown_app", _refused("This app is not registered here. Register it again."))
        said = dict(parse_qsl(urlsplit(target).query)) if target else json.loads(body or b"{}")
        return self._problem(scope, "bad_request", _refused(said.get("error_description"), said.get("error")))

    def _problem(self, scope: Scope, code: str, for_programs: Response) -> Response:
        if "text/html" not in Headers(scope=scope).get("accept", ""):
            return for_programs
        return RedirectResponse(f"{issuer(self.services.settings)}/connect-ai?problem={code}", 302)


class PerUserLimits:
    """Runs after the token was checked, so that nobody can use up another user's requests."""

    def __init__(self, app: ASGIApp, services: Services):
        self.app, self.services = app, services

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        user = scope.get("user")
        if not isinstance(user, AuthenticatedUser):
            return await self.app(scope, receive, send)
        user_id, quota = user.access_token.subject or "", self.services.user_quotas["POST /mcp"]
        if not quota.allow(user_id):
            return await _too_many(quota)(scope, receive, send)
        try:        # before taking a slot, or an app that never finishes its requests would block the user's others
            _, receive = await _read_body(scope, receive)
        except ClientDisconnect:
            return None
        except HTTPException as error:
            return await _refused(error.detail, None, error.status_code, error.headers)(scope, receive, send)
        async with self.services.ai_slots(user_id):
            await self.app(scope, receive, send)


def mount(app: FastAPI, services: Services, server: MCPServer) -> AbstractAsyncContextManager[None]:
    """Adds the endpoints at the root, where clients look for them. They work while the returned context is open."""
    address = AnyUrl(services.settings.public_url)
    if address.scheme != "https" and address.host not in LOOPBACK:
        log.warning("AI apps cannot connect: SA_PUBLIC_URL is neither https nor localhost")
        return nullcontext()
    settings = auth_settings(services.settings)
    inner = server.streamable_http_app(
        stateless_http=True, json_response=True,
        # The check protects servers on localhost that trust whoever reaches them. This one wants a bearer token for
        # every call, which a hostile web page does not have, and behind a proxy the Host header is not ours to know.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    inner.user_middleware.append(Middleware(PerUserLimits, services=services))
    metadata = build_metadata(settings.issuer_url, None, settings.client_registration_options,
                              settings.revocation_options)
    metadata.authorization_response_iss_parameter_supported = True      # strict clients refuse an unannounced `iss`
    path = "/.well-known/oauth-authorization-server"
    app.router.routes.append(Route(path, cors_middleware(MetadataHandler(metadata).handle, ["GET", "OPTIONS"]),
                                   methods=["GET", "OPTIONS"]))
    door = FrontDoor(inner, services)
    app.router.routes.extend(Route(route.path, door) for route in inner.routes if route.path != path)
    return server.session_manager.run()
