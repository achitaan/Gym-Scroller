from __future__ import annotations

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import demo
from ..ai.oauth import open_request
from ..contracts import Session, SyncResult, UnitSystem
from ..errors import AppError
from ..hevy import GrantRejected
from ..security import (
    AI_COOKIE,
    DEMO_LIFETIME,
    SESSION_LIFETIME,
    STATE_COOKIE,
    STATE_LIFETIME_S,
    client_address,
    cookie_name,
    from_own_site,
)
from ..storage import Repo, purge_expired, purge_user
from ..storage.models import BodyWeightRow, BrowserSession, User
from . import calls
from .deps import (
    Context,
    Ctx,
    Db,
    OptionalCtx,
    Services,
    Svc,
    clear_session_cookie,
    session_view,
    set_session_cookie,
)

router = APIRouter()
log = logging.getLogger(__name__)


class MePatch(BaseModel):
    units: UnitSystem | None = None
    # Taking the consent back is one tap. Giving it goes over hevy.com, like the first time.
    body_measurements_consent: Literal[False] | None = None


def _open_session(svc: Services, db: AsyncSession, user_id: str, lifetime: timedelta) -> str:
    token, now = secrets.token_urlsafe(32), datetime.now(UTC)
    db.add(BrowserSession(token_hash=svc.signer.session_hash(token), user_id=user_id, created_at=now,
                          expires_at=now + lifetime))
    return token


async def _close_session(ctx: Context) -> None:
    """Ends this browser's session. A demo lifter has no other way back in, so it is deleted with it."""
    if ctx.user.is_demo:
        await purge_user(ctx.db, ctx.user.id)
    else:
        await ctx.db.execute(delete(BrowserSession).where(
            BrowserSession.token_hash == ctx.services.signer.session_hash(ctx.token)))


@router.get("/session")
async def get_session(svc: Svc, ctx: OptionalCtx) -> Session:
    return await session_view(svc, ctx)


@router.get("/auth/hevy/start")
async def start(request: Request, svc: Svc, measurements: bool = False) -> RedirectResponse:
    if not from_own_site(request.headers, svc.settings):    # a foreign link must not tick the consent box
        return RedirectResponse("/", 302)
    if not svc.settings.hevy_configured:
        return RedirectResponse("/?auth_error=not_configured", 302)
    state, cookie = svc.signer.new_state(measurements)
    response = RedirectResponse(svc.oauth.authorize_url(state), 302)
    secure = svc.settings.secure_cookies
    response.set_cookie(cookie_name(STATE_COOKIE, secure), cookie, max_age=STATE_LIFETIME_S, httponly=True,
                        secure=secure, samesite="lax", path="/")
    return response


@router.get("/auth/hevy/callback")
async def callback(request: Request, svc: Svc, db: Db, ctx: OptionalCtx, code: str | None = None,
                   state: str | None = None, error: str | None = None) -> RedirectResponse:
    secure = svc.settings.secure_cookies
    state_cookie = cookie_name(STATE_COOKIE, secure)

    ai_request = request.cookies.get(cookie_name(AI_COOKIE, secure))
    waiting = await open_request(db, svc.signer, ai_request)
    await db.commit()
    # Whoever came here to connect an AI app goes on with that.
    page = f"/connect-ai?request={ai_request}&" if waiting else "/?"

    def finish(result: str) -> RedirectResponse:
        response = RedirectResponse(page + result, 302)
        response.delete_cookie(state_cookie, path="/", httponly=True, secure=secure, samesite="lax")
        return response

    if error:       # nothing is granted on this path, so it does not depend on the state
        return finish(f"auth_error={'access_denied' if error == 'access_denied' else 'hevy_error'}")
    consent = svc.signer.check_state(state, request.cookies.get(state_cookie))
    if consent is None:
        return finish("auth_error=state_mismatch")
    if not code:
        return finish("auth_error=hevy_error")
    try:
        grant = await svc.oauth.exchange(code)
    except (GrantRejected, AppError):
        return finish("auth_error=exchange_failed")

    user = await db.scalar(select(User).where(User.hevy_user_id == grant.user_id))
    is_new = user is None
    if user is None:
        user = User(id=str(uuid.uuid4()), hevy_user_id=grant.user_id, created_at=datetime.now(UTC))
        db.add(user)
    user.username, user.profile_pic, user.body_measurements_consent = grant.username, grant.profile_pic, consent
    await db.flush()
    if not consent:
        await db.execute(delete(BodyWeightRow).where(BodyWeightRow.user_id == user.id))
    await db.merge(svc.oauth.seal(user.id, grant))
    if ctx:
        await _close_session(ctx)
    token = _open_session(svc, db, user.id, SESSION_LIFETIME)
    await db.commit()
    if is_new:
        try:
            user.units = (await svc.sync.units(user.id) or UnitSystem.metric).value
            await db.commit()
        except AppError as reason:
            log.info("Units not read from Hevy (%s); staying with metric", reason.code)
    response = finish("connected=1")
    set_session_cookie(response, svc, token, SESSION_LIFETIME)
    return response


@router.post("/auth/demo")
async def start_demo(request: Request, response: Response, svc: Svc, db: Db, ctx: OptionalCtx) -> Session:
    if not from_own_site(request.headers, svc.settings):
        raise AppError(403, "cross_site", "Open the demo from this site.")
    if ctx and ctx.user.is_demo:
        return await session_view(svc, ctx)
    if not svc.demo_quota.allow(client_address(request, svc.settings.trusted_proxies)):
        raise AppError(429, "too_many_demos", "Too many demos were started from this network. Try again in an hour.")
    now = datetime.now(UTC)
    prepared = await demo.prepare(now)          # before the first write, so that nobody waits for our lock meanwhile
    await purge_expired(db, now)
    user = User(id=str(uuid.uuid4()), username="Demo lifter", is_demo=True, units="metric",
                body_measurements_consent=True, last_sync_at=now, created_at=now, expires_at=now + DEMO_LIFETIME)
    db.add(user)
    await db.flush()
    if ctx:
        await _close_session(ctx)
    token = _open_session(svc, db, user.id, DEMO_LIFETIME)
    repo = Repo(db, user.id)
    await demo.fill(repo, prepared)
    await db.commit()
    set_session_cookie(response, svc, token, DEMO_LIFETIME)
    return await session_view(svc, Context(user, token, db, repo, svc))


@router.post("/auth/logout", status_code=204)
async def logout(response: Response, ctx: Ctx) -> None:
    await _close_session(ctx)
    await ctx.db.commit()
    clear_session_cookie(response, ctx.services.settings.secure_cookies)


@router.post("/auth/disconnect", status_code=204)
async def disconnect(response: Response, ctx: Ctx) -> None:
    await purge_user(ctx.db, ctx.user.id)
    await ctx.db.commit()
    clear_session_cookie(response, ctx.services.settings.secure_cookies)


@router.patch("/me")
async def patch_me(body: MePatch, ctx: Ctx) -> Session:
    if body.units:
        ctx.user.units = body.units.value
    if body.body_measurements_consent is False:
        ctx.user.body_measurements_consent = False
        await ctx.db.execute(delete(BodyWeightRow).where(BodyWeightRow.user_id == ctx.user.id))
    await ctx.db.commit()
    return await session_view(ctx.services, ctx)


@router.get("/me/export")
async def export(ctx: Ctx) -> JSONResponse:
    repo, user, now = ctx.repo, ctx.user, datetime.now(UTC)
    data = {
        "exported_at": now.isoformat(),
        "is_demo": user.is_demo,
        "account": {"username": user.username, "profile_pic": user.profile_pic, "hevy_user_id": user.hevy_user_id,
                    "units": user.units, "body_measurements_consent": user.body_measurements_consent,
                    "created_at": user.created_at.isoformat()},
        "workouts": await repo.workouts(), "exercise_templates": await repo.templates(),
        "routines": await repo.routines(), "body_weights": await repo.body_weights(),
        "analyses": await repo.analyses(limit=None), "experiments": await repo.experiments(),
        "proposals": await repo.proposals(), "coach_notes": await repo.notes(),
        "ai_connections": await repo.connections(),
        "calls": (await calls.board(ctx)).calls,        # as on the screen: a hidden number stays hidden here too
    }
    plain = {k: [i.model_dump(mode="json") for i in v] if isinstance(v, list) else v for k, v in data.items()}
    name = f"second-attempt-{'demo-' if user.is_demo else ''}{now:%Y-%m-%d}.json"
    return JSONResponse(plain, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/sync")
async def sync(ctx: Ctx) -> SyncResult:
    if ctx.user.is_demo:
        repo = ctx.repo
        return SyncResult(
            workouts=await repo.workout_count(), templates=len(await repo.templates()),
            routines=len(await repo.routines()), body_weights=len(await repo.body_weights()),
            finished_at=datetime.now(UTC), message="Demo data. Nothing was fetched from Hevy.")
    return await ctx.services.sync.run(ctx.user.id)
