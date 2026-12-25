"""HTTP access to the Hevy API. Documented at https://developers.hevy.com/docs."""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from itertools import takewhile
from typing import Any, Protocol

import httpx

from ..config import Settings
from ..errors import HevyRateLimited, HevyRejected, HevyUnavailable

# Hevy allows 1,000 requests per 5 minutes per IP address, shared by all our users. Staying at 900 leaves
# room for a window that is not aligned with ours.
IP_LIMIT, WINDOW_S = 900, 300.0
ROUTINE_WRITES_PER_ACCOUNT = 15         # Hevy allows 20 per 5 minutes, shared with the user's other apps
MAX_WAIT_S = 20.0                       # longer than this and the user is better served by an error
COOLDOWN_S = 60.0                       # a 429 carries no Retry-After; stop asking for a while
CONCURRENCY = 5

PAGE_SIZE = {"workouts": 10, "workouts/events": 10, "routines": 10, "body_measurements": 10, "exercise_templates": 100}
ITEMS_KEY = {"workouts/events": "events"}


@dataclass(frozen=True)
class Batch:
    items: list[dict[str, Any]]
    last_page: int
    page_count: int


class RateLimiter:
    def __init__(self, limit: int = IP_LIMIT, window_s: float = WINDOW_S,
                 clock: Callable[[], float] = time.monotonic, max_wait_s: float = MAX_WAIT_S):
        self.limit, self.window_s, self.clock, self.max_wait_s = limit, window_s, clock, max_wait_s
        self._sent: deque[float] = deque()
        self._blocked_until = float("-inf")

    async def acquire(self) -> None:
        deadline = self.clock() + self.max_wait_s
        while True:
            now = self.clock()
            if now < self._blocked_until:
                raise HevyRateLimited
            while self._sent and self._sent[0] <= now - self.window_s:
                self._sent.popleft()
            if len(self._sent) < self.limit:
                self._sent.append(now)
                return
            free_at = self._sent[0] + self.window_s
            if free_at > deadline:
                raise HevyRateLimited
            await asyncio.sleep(free_at - now)

    def cool_down(self) -> None:
        self._blocked_until = self.clock() + COOLDOWN_S


class TokenSource(Protocol):
    async def access_token(self, user_id: str, rejected: str | None = None) -> str: ...


class HevyClient:
    """One instance per process: it owns the shared rate limit and the connection pool."""

    def __init__(self, http: httpx.AsyncClient, settings: Settings, tokens: TokenSource, limiter: RateLimiter):
        self._http, self._base, self._tokens, self._limiter = http, settings.hevy_api_url.rstrip("/"), tokens, limiter
        self._writes: dict[str, RateLimiter] = defaultdict(
            lambda: RateLimiter(ROUTINE_WRITES_PER_ACCOUNT, max_wait_s=0))

    async def get(self, user_id: str, path: str, **params: Any) -> dict[str, Any]:
        for attempt in (0, 1):
            try:
                return await self._call(user_id, "GET", path, params=params)
            except HevyUnavailable:
                if attempt:
                    raise
                await asyncio.sleep(0.5)
        raise AssertionError("unreachable")

    async def put_routine(self, user_id: str, routine_id: str, body: dict[str, Any]) -> None:
        """Never retried on failure: after a timeout we cannot know whether Hevy applied it."""
        await self._writes[user_id].acquire()
        await self._call(user_id, "PUT", f"routines/{routine_id}", json=body)

    async def pages(self, user_id: str, path: str, max_pages: int, **params: Any) -> tuple[list[dict[str, Any]], int]:
        """Returns (items in order, page count reported by Hevy). Reads at most max_pages pages."""
        found: list[dict[str, Any]] = []
        count = 1
        async for batch in self.batches(user_id, path, 1, max_pages, **params):
            found += batch.items
            count = batch.page_count
        return found, count

    async def batches(self, user_id: str, path: str, start: int, max_pages: int, **params: Any) -> AsyncIterator[Batch]:
        """Consecutive pages from `start`, a few at a time. Pages read before a failure are yielded before it raises,
        so the caller can keep them and continue from there later."""
        key = ITEMS_KEY.get(path, path)

        async def page(number: int) -> dict[str, Any]:
            try:
                return await self.get(user_id, path, page=number, pageSize=PAGE_SIZE[path], **params)
            except HevyRejected as error:
                if error.upstream_status == 404:        # past the last page
                    return {}
                raise

        first = await page(start)
        count = int(first.get("page_count") or 1)
        yield Batch(first.get(key) or [], start, count)
        last = min(count, start + max_pages - 1)
        for begin in range(start + 1, last + 1, CONCURRENCY):
            numbers = range(begin, min(begin + CONCURRENCY, last + 1))
            answers = await asyncio.gather(*map(page, numbers), return_exceptions=True)
            good = list(takewhile(lambda a: not isinstance(a, BaseException), answers))
            if good:
                yield Batch([item for body in good for item in body.get(key) or []], numbers[len(good) - 1], count)
            if len(good) < len(answers):
                raise answers[len(good)]

    async def _call(self, user_id: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        token = await self._tokens.access_token(user_id)
        response = await self._send(method, path, token, **kwargs)
        if response.status_code == 401:
            token = await self._tokens.access_token(user_id, rejected=token)
            response = await self._send(method, path, token, **kwargs)
        if response.status_code == 429:
            self._limiter.cool_down()
            raise HevyRateLimited
        if response.status_code >= 500 or response.status_code == 401:
            raise HevyUnavailable
        if response.status_code >= 400:
            raise HevyRejected(response.status_code)
        if not response.content:
            return {}
        try:
            body = response.json()
        except ValueError as error:
            raise HevyUnavailable("Hevy sent an answer we could not read.") from error
        return body if isinstance(body, dict) else {}

    async def _send(self, method: str, path: str, token: str, **kwargs: Any) -> httpx.Response:
        await self._limiter.acquire()
        try:
            return await self._http.request(method, f"{self._base}/v1/{path}",
                                            headers={"Authorization": f"Bearer {token}"}, **kwargs)
        except httpx.HTTPError as error:
            raise HevyUnavailable from error
