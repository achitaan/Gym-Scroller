from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from .ai import oauth as ai_oauth
from .ai import server as ai_server
from .config import Settings, get_settings
from .contracts import ApiError
from .errors import AppError, HevyDisconnected, HevyKeyLost, not_found
from .hevy import HevyClient, HevyOAuth, HevySync, RateLimiter
from .routes import api
from .routes.analyses import delete_abandoned_uploads
from .routes.deps import Services, admit_large_body, clear_session_cookie
from .security import BodyLimit, ErrorBoundary, SecurityHeaders, Signer, TokenVault
from .storage import SessionMaker, create_tables, make_engine, make_sessions, purge_expired
from .storage.models import AiClientRow, OAuthToken
from .web import mount_web

PURGE_EVERY_S = 900
log = logging.getLogger(__name__)


def _strip_query(record: logging.LogRecord) -> bool:
    """Access logs keep the path only: the OAuth callback carries the authorization code in its query."""
    if isinstance(record.args, tuple) and len(record.args) == 5:       # client, method, target, version, status
        client, method, target, *rest = record.args
        record.args = (client, method, str(target).partition("?")[0], *rest)
    return True


async def _purge_forever(sessions: SessionMaker) -> None:
    while True:
        try:
            async with sessions() as db:
                await purge_expired(db, datetime.now(UTC))
                await db.commit()
        except SQLAlchemyError:
            log.exception("Purge of expired sessions failed; retrying later")
        await asyncio.sleep(PURGE_EVERY_S)


async def _reseal_tokens(sessions: SessionMaker, vault: TokenVault) -> None:
    """After a key was added in front: move every token to it, so the old key can be dropped at the next start."""
    async with sessions() as db:
        for row in await db.scalars(select(OAuthToken).with_for_update()):
            try:
                row.access_token, row.refresh_token = vault.reseal(row.access_token), vault.reseal(row.refresh_token)
            except HevyKeyLost:
                log.warning("A stored Hevy connection cannot be opened with any SA_TOKEN_KEY; its user must reconnect")
        for client in await db.scalars(select(AiClientRow).with_for_update()):
            try:
                client.doc = vault.reseal(client.doc)
            except HevyKeyLost:
                log.warning("A registered AI app cannot be opened with any SA_TOKEN_KEY; it must register again")
        await db.commit()


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """`transport` replaces the network towards Hevy in tests."""
    settings = settings or get_settings()
    settings.check()
    for chatty in ("httpx", "httpx2", "mcp"):       # they log addresses, which can carry codes and tokens
        logging.getLogger(chatty).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(_strip_query)
    engine = make_engine(settings.database_url)
    sessions = make_sessions(engine)
    http = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), transport=transport)
    limiter = RateLimiter()
    oauth = HevyOAuth(http, settings, sessions, limiter)
    client = HevyClient(http, settings, oauth, limiter)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.database_url.startswith("sqlite"):
            await create_tables(engine)
        if len(settings.token_keys) > 1:
            await _reseal_tokens(sessions, TokenVault(settings))
        await asyncio.to_thread(delete_abandoned_uploads)
        purge = asyncio.create_task(_purge_forever(sessions))
        async with ai_apps:
            yield
        purge.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await purge
        await http.aclose()
        await engine.dispose()

    docs = None if settings.is_production else "/api/docs"
    app = FastAPI(title="Second Attempt", lifespan=lifespan, docs_url=docs, redoc_url=None,
                  openapi_url=None if settings.is_production else "/api/openapi.json")
    services = Services(settings, sessions, Signer(settings), client, oauth, HevySync(client, sessions))
    app.state.services = services
    app.add_middleware(BodyLimit, max_upload_mb=settings.max_upload_mb, admit=admit_large_body)
    app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=5)     # level 9 costs 7 times the CPU for 1%
    app.add_middleware(ErrorBoundary)
    app.add_middleware(SecurityHeaders, https=settings.secure_cookies)

    def answer(status: int, code: str, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
        return JSONResponse(ApiError(code=code, message=message).model_dump(), status, headers)

    @app.exception_handler(AppError)
    async def on_app_error(_: Request, error: AppError) -> JSONResponse:
        response = answer(error.status, error.code, error.message)
        if isinstance(error, HevyDisconnected):
            clear_session_cookie(response, settings.secure_cookies)
        return response

    @app.exception_handler(HTTPException)
    async def on_http_error(_: Request, error: HTTPException) -> JSONResponse:
        return answer(error.status_code, f"http_{error.status_code}", str(error.detail), error.headers)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"] if part != "body")
        return answer(422, "invalid", f"{where}: {first['msg']}" if where else first["msg"])

    @app.get("/healthz", include_in_schema=False)
    @app.get("/api/healthz")
    async def healthz() -> dict[str, str]:
        async with sessions() as db:
            await db.execute(text("select 1"))
        return {"status": "ok"}

    ai_apps = ai_oauth.mount(app, services, ai_server.build(services, ai_oauth.Provider(services)))

    @app.get("/.well-known/{path:path}", include_in_schema=False)
    async def no_such_metadata(path: str) -> None:
        """AI apps try several addresses, and the web app's page would look like an answer to them."""
        raise not_found("This address")

    app.include_router(api)
    mount_web(app, Path(settings.web_dist))
    return app


def __getattr__(name: str) -> FastAPI:
    """`second_attempt.main:app` is built on first use, so importing create_app needs no configuration."""
    if name != "app":
        raise AttributeError(name)
    globals()["app"] = create_app()
    return globals()["app"]
