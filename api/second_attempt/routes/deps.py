from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..contracts import Session, UnitSystem
from ..errors import AppError, NotSignedIn
from ..hevy import HevyClient, HevyOAuth, HevySync, UserLocks
from ..security import (
    ANALYSES_PATH,
    KNOWN_REGISTER,
    LARGE_BODIES_AT_ONCE,
    SESSION_COOKIE,
    UPLOAD_PATH,
    VIDEOS_AT_ONCE,
    Quota,
    Room,
    Signer,
    Upload,
    UserSlots,
    cookie_name,
)
from ..storage import Repo, SessionMaker
from ..storage.models import BrowserSession, User

SAFE_METHODS = {"GET", "HEAD"}
REQUESTS_AT_ONCE = 3                # per user; a page asks for a few things at a time
LARGE_BODIES = {ANALYSES_PATH, UPLOAD_PATH}
OVERALL = "all"


def user_quotas() -> dict[str, Quota]:
    """Requests per user and seconds. Generous for a person, tight for a script on a free demo account."""
    return {
        OVERALL: Quota(600, 60),
        f"POST {UPLOAD_PATH}": Quota(10, 3600),
        f"POST {ANALYSES_PATH}": Quota(60, 3600),
        "POST /api/meet/plan": Quota(120, 60),
        "POST /api/sync": Quota(15, 300),                       # all users share one limit at Hevy
        "GET /api/exercise-history": Quota(60, 300),
        "GET /api/calls/replay": Quota(20, 60),                 # walks through the whole log
        "POST /mcp": Quota(120, 60),
    }


def address_quotas() -> dict[str, Quota]:
    """For AI apps signing in. Claude and ChatGPT do that for all their users from a few addresses, so they count
    apart when they register."""
    return {"/authorize": Quota(60, 60), "/register": Quota(120, 3600), KNOWN_REGISTER: Quota(3000, 3600),
            "/token": Quota(600, 60), "/revoke": Quota(600, 60)}


@dataclass
class Services:
    settings: Settings
    sessions: SessionMaker
    signer: Signer
    client: HevyClient
    oauth: HevyOAuth
    sync: HevySync
    demo_quota: Quota = field(default_factory=lambda: Quota(60, 3600))     # an office shares one address
    user_quotas: dict[str, Quota] = field(default_factory=user_quotas)
    address_quotas: dict[str, Quota] = field(default_factory=address_quotas)
    user_slots: UserSlots = field(default_factory=lambda: UserSlots(REQUESTS_AT_ONCE))
    ai_slots: UserSlots = field(default_factory=lambda: UserSlots(REQUESTS_AT_ONCE))    # apart, so the page never waits
    large_bodies: Room = field(default_factory=lambda: Room(LARGE_BODIES_AT_ONCE))
    videos: Room = field(default_factory=lambda: Room(VIDEOS_AT_ONCE))
    write_locks: UserLocks = field(default_factory=UserLocks)
    vision_slot: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))   # tracking fills the CPU


@dataclass
class Context:
    user: User
    token: str
    db: AsyncSession
    repo: Repo
    services: Services


def services(request: Request) -> Services:
    return request.app.state.services


async def database(svc: Annotated[Services, Depends(services)]) -> AsyncIterator[AsyncSession]:
    async with svc.sessions() as db:
        yield db


async def _signed_in(request: Request, svc: Services, db: AsyncSession) -> tuple[User, str] | None:
    token = request.cookies.get(cookie_name(SESSION_COOKIE, svc.settings.secure_cookies))
    if not token:
        return None
    user = await db.scalar(
        select(User).join(BrowserSession, BrowserSession.user_id == User.id)
        .where(BrowserSession.token_hash == svc.signer.session_hash(token),
               BrowserSession.expires_at > datetime.now(UTC)))
    return (user, token) if user else None


def _check(request: Request, svc: Services, user: User, token: str) -> None:
    if request.method not in SAFE_METHODS and not svc.signer.csrf_ok(token, request.headers.get("x-csrf-token")):
        raise AppError(403, "csrf", "This page is out of date. Reload it and try again.")
    path = request.scope["path"]        # not request.url, which is built from the Host header
    names = [OVERALL, f"{request.method} {path}", f"{request.method} {path.rpartition('/')[0]}"]
    if not all(svc.user_quotas[name].allow(user.id) for name in names if name in svc.user_quotas):
        raise AppError(429, "too_many_requests", "You sent too many requests of this kind. Wait a while and try again.")


async def admit_large_body(request: Request, size: int) -> Upload:
    svc, path = services(request), request.scope["path"]
    async with svc.sessions() as db:
        found = await _signed_in(request, svc, db)
    if found is None:
        raise NotSignedIn
    user, token = found
    upload = (svc.videos.enter(user.id, 1, user.is_demo) if path == UPLOAD_PATH
              else svc.large_bodies.enter(user.id, size, user.is_demo))
    try:
        if path in LARGE_BODIES:        # the others are checked once they have arrived
            _check(request, svc, user, token)
    except AppError:
        upload.leave()
        raise
    return upload


async def optional_context(request: Request, svc: Annotated[Services, Depends(services)],
                           db: Annotated[AsyncSession, Depends(database)]) -> Context | None:
    found = await _signed_in(request, svc, db)
    await db.commit()       # returns the connection to the pool while the handler talks to Hevy or computes
    return Context(*found, db, Repo(db, found[0].id), svc) if found else None


async def require_context(request: Request,
                          ctx: Annotated[Context | None, Depends(optional_context)]) -> AsyncIterator[Context]:
    if ctx is None:
        raise NotSignedIn
    if not (request.method == "POST" and request.scope["path"] in LARGE_BODIES):     # admit_large_body checked those
        _check(request, ctx.services, ctx.user, ctx.token)
    async with ctx.services.user_slots(ctx.user.id):
        yield ctx


Ctx = Annotated[Context, Depends(require_context)]
OptionalCtx = Annotated[Context | None, Depends(optional_context)]
Svc = Annotated[Services, Depends(services)]
Db = Annotated[AsyncSession, Depends(database)]


async def session_view(svc: Services, ctx: Context | None) -> Session:
    if ctx is None:
        return Session(authenticated=False, hevy_configured=svc.settings.hevy_configured)
    user = ctx.user
    return Session(
        authenticated=True, is_demo=user.is_demo, username=user.username, profile_pic=user.profile_pic,
        units=UnitSystem(user.units), hevy_configured=svc.settings.hevy_configured,
        body_measurements_consent=user.body_measurements_consent, last_sync_at=user.last_sync_at,
        workout_count=await ctx.repo.workout_count(), csrf_token=svc.signer.csrf_token(ctx.token))


def set_session_cookie(response: Response, svc: Services, token: str, lifetime: timedelta) -> None:
    secure = svc.settings.secure_cookies
    response.set_cookie(cookie_name(SESSION_COOKIE, secure), token, max_age=int(lifetime.total_seconds()),
                        httponly=True, secure=secure, samesite="lax", path="/")


def clear_session_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(cookie_name(SESSION_COOKIE, secure), httponly=True, secure=secure, samesite="lax", path="/")
