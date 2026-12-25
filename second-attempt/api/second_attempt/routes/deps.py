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
from ..errors import AppError
from ..hevy import HevyClient, HevyOAuth, HevySync, UserLocks
from ..security import SESSION_COOKIE, IpQuota, Signer
from ..storage import Repo, SessionMaker
from ..storage.models import BrowserSession, User

SAFE_METHODS = {"GET", "HEAD"}


@dataclass
class Services:
    settings: Settings
    sessions: SessionMaker
    signer: Signer
    client: HevyClient
    oauth: HevyOAuth
    sync: HevySync
    demo_quota: IpQuota = field(default_factory=IpQuota)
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


async def optional_context(request: Request, svc: Annotated[Services, Depends(services)],
                           db: Annotated[AsyncSession, Depends(database)]) -> Context | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    user = await db.scalar(
        select(User).join(BrowserSession, BrowserSession.user_id == User.id)
        .where(BrowserSession.token_hash == svc.signer.session_hash(token),
               BrowserSession.expires_at > datetime.now(UTC)))
    await db.commit()       # returns the connection to the pool while the handler talks to Hevy or computes
    return Context(user, token, db, Repo(db, user.id), svc) if user else None


async def require_context(request: Request, ctx: Annotated[Context | None, Depends(optional_context)]) -> Context:
    if ctx is None:
        raise AppError(401, "not_signed_in", "Connect Hevy or open the demo first.")
    if request.method not in SAFE_METHODS and not ctx.services.signer.csrf_ok(
            ctx.token, request.headers.get("x-csrf-token")):
        raise AppError(403, "csrf", "This page is out of date. Reload it and try again.")
    return ctx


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
    response.set_cookie(SESSION_COOKIE, token, max_age=int(lifetime.total_seconds()), httponly=True,
                        secure=svc.settings.secure_cookies, samesite="lax", path="/")


def clear_session_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=secure, samesite="lax", path="/")
