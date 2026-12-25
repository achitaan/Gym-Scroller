"""The user's side of connecting an AI app: agree, refuse, look, disconnect. `ai/oauth.py` has the app's side."""
from __future__ import annotations

from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import AnyUrl

from ..ai import oauth
from ..contracts import AiDecision, AiOverview, AiRedirect, AiRequest
from ..errors import not_found
from ..security import AI_COOKIE, cookie_name
from ..storage.models import AiRequestRow
from .deps import Ctx

router = APIRouter(prefix="/ai")


async def _started_here(request_id: str, request: Request, ctx: Ctx) -> AiRequestRow:
    """Only the browser that began the request may decide on it."""
    cookie = request.cookies.get(cookie_name(AI_COOKIE, ctx.services.settings.secure_cookies), "")
    row = await oauth.open_request(ctx.db, ctx.services.signer, request_id)
    if row is None or not compare_digest(cookie.encode(), request_id.encode()):
        raise oauth.request_gone()
    return row


Waiting = Annotated[AiRequestRow, Depends(_started_here)]


def _done(target: str, response: Response, ctx: Ctx) -> AiRedirect:
    secure = ctx.services.settings.secure_cookies
    response.delete_cookie(cookie_name(AI_COOKIE, secure), path="/", httponly=True, secure=secure, samesite="lax")
    return AiRedirect(redirect_to=target)


@router.get("")
async def overview(ctx: Ctx) -> AiOverview:
    settings = ctx.services.settings
    address = AnyUrl(settings.public_url)
    return AiOverview(
        server_url=settings.mcp_url, connections=await ctx.repo.connections(), notes=await ctx.repo.notes(),
        filmed_sets=await ctx.repo.analysis_count(),
        reachable=address.scheme == "https" and address.host not in oauth.LOOPBACK,
        training_kinds=[kind for kind in ("claude", "chatgpt", "other")
                        if oauth.may_get_training(settings, ctx.user, kind)])


@router.get("/requests/{request_id}")
async def show(request_id: str, row: Waiting, ctx: Ctx) -> AiRequest:
    return oauth.describe(ctx, request_id, row)


@router.post("/requests/{request_id}/approve")
async def approve(decision: AiDecision, row: Waiting, response: Response, ctx: Ctx) -> AiRedirect:
    return _done(await oauth.approve(ctx, row, decision.share_training), response, ctx)


@router.post("/requests/{request_id}/deny")
async def deny(row: Waiting, response: Response, ctx: Ctx) -> AiRedirect:
    return _done(await oauth.deny(ctx, row), response, ctx)


@router.delete("/connections/{connection_id}", status_code=204)
async def disconnect(connection_id: UUID, ctx: Ctx) -> None:
    if not await oauth.drop_connection(ctx.db, ctx.user.id, str(connection_id)):
        raise not_found("This connection")
    await ctx.db.commit()


@router.delete("/notes/{note_id}", status_code=204)
async def delete_note(note_id: str, ctx: Ctx) -> None:
    if not await ctx.repo.delete_note(note_id):
        raise not_found("This note")
    await ctx.db.commit()
