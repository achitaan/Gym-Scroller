"""OAuth against Hevy, as documented at https://developers.hevy.com/authentication."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from weakref import WeakValueDictionary

import httpx
from sqlalchemy import select

from ..config import Settings
from ..errors import AppError, HevyDisconnected, HevyRateLimited, HevyUnavailable
from ..security import TokenVault
from ..storage import SessionMaker, purge_user
from ..storage.models import OAuthToken
from .client import RateLimiter

REFRESH_MARGIN = timedelta(seconds=60)
DEFAULT_LIFETIME_S = 3600
# These say that OUR credentials or request are wrong. The user did nothing, so their data must stay.
OUR_FAULT = {"invalid_client", "unauthorized_client", "invalid_request", "unsupported_grant_type"}


@dataclass(frozen=True, repr=False)
class TokenGrant:
    access_token: str
    refresh_token: str
    expires_at: datetime
    user_id: str | None
    username: str | None
    profile_pic: str | None


class GrantRejected(Exception):
    pass


class UserLocks:
    """One asyncio lock per user, dropped when nobody holds it."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def __call__(self, user_id: str) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())


class HevyOAuth:
    def __init__(self, http: httpx.AsyncClient, settings: Settings, sessions: SessionMaker, limiter: RateLimiter):
        self._http, self._settings, self._sessions, self._limiter = http, settings, sessions, limiter
        self._vault = TokenVault(settings)
        self._locks = UserLocks()

    def authorize_url(self, state: str) -> str:
        query = {"client_id": self._settings.hevy_client_id, "redirect_uri": self._settings.redirect_uri,
                 "state": state}
        return f"{self._settings.hevy_authorize_url}?{urlencode(query)}"

    async def exchange(self, code: str) -> TokenGrant:
        grant = await self._token_request(grant_type="authorization_code", code=code)
        if not grant.user_id:
            raise GrantRejected
        return grant

    def seal(self, user_id: str, grant: TokenGrant) -> OAuthToken:
        return OAuthToken(user_id=user_id, access_token=self._vault.seal(grant.access_token),
                          refresh_token=self._vault.seal(grant.refresh_token), expires_at=grant.expires_at)

    async def access_token(self, user_id: str, rejected: str | None = None) -> str:
        """A usable access token. Pass the token Hevy just answered 401 to as `rejected` to force a refresh.

        Refresh tokens work once, so concurrent callers queue here (and on the row lock across processes),
        and the new pair is committed before anyone can use it.
        """
        async with self._locks(user_id), self._sessions() as db:
            row = await db.scalar(select(OAuthToken).where(OAuthToken.user_id == user_id).with_for_update())
            if row is None:
                raise HevyDisconnected
            current = self._vault.open(row.access_token)
            if current != rejected and row.expires_at > datetime.now(UTC) + REFRESH_MARGIN:
                return current
            try:
                grant = await self._token_request(grant_type="refresh_token",
                                                  refresh_token=self._vault.open(row.refresh_token))
            except GrantRejected:
                await purge_user(db, user_id)
                await db.commit()
                raise HevyDisconnected from None
            sealed = self.seal(user_id, grant)
            row.access_token, row.refresh_token, row.expires_at = (
                sealed.access_token, sealed.refresh_token, sealed.expires_at)
            await db.commit()
            return grant.access_token

    async def _token_request(self, **form: str) -> TokenGrant:
        await self._limiter.acquire()
        try:
            response = await self._http.post(self._settings.hevy_token_url, data={
                **form, "client_id": self._settings.hevy_client_id, "client_secret": self._settings.hevy_client_secret})
        except httpx.HTTPError as error:
            raise HevyUnavailable from error
        try:
            body = response.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if response.status_code == 429:
            self._limiter.cool_down()
            raise HevyRateLimited
        if response.status_code in {400, 401}:
            if body.get("error") in OUR_FAULT:
                raise AppError(502, "hevy_client_rejected", "Hevy did not accept this app's credentials.")
            raise GrantRejected
        if response.status_code != 200 or not body.get("access_token") or not body.get("refresh_token"):
            raise HevyUnavailable
        lifetime = timedelta(seconds=float(body.get("expires_in") or DEFAULT_LIFETIME_S))
        return TokenGrant(body["access_token"], body["refresh_token"], datetime.now(UTC) + lifetime,
                          body.get("user_id"), body.get("username"), body.get("profile_pic"))
