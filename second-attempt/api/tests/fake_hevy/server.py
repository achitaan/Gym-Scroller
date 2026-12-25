"""A test-only stand-in for hevy.com and api.hevyapp.com, following developers.hevy.com to the letter.

Every documented response is checked against openapi.json before it leaves; a mismatch is recorded in `drift`, which
the tests require to be empty. Two things the documentation leaves open are assumptions here: a rejected token request
answers `rejection` (status and body), and a page past the last one answers 404.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import data, schema

CLIENT_ID, CLIENT_SECRET = "client-id", "client-secret"
PAGE_SIZES = {"workouts": 10, "workouts/events": 10, "routines": 10, "body_measurements": 10, "exercise_templates": 100}


@dataclass(frozen=True)
class Seen:
    method: str
    path: str
    query: dict[str, str]
    status: int


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class FakeHevy:
    def __init__(self, redirect_uri: str = "http://localhost:8000/api/auth/hevy/callback") -> None:
        self.redirect_uri, self.webhook_url = redirect_uri, None
        self.workouts: dict[str, list[dict]] = {}
        self.deleted: dict[str, list[dict]] = {}
        self.routines: dict[str, list[dict]] = {}
        self.weights: dict[str, list[dict]] = {}
        self.weight_unit: dict[str, str] = {}
        self.codes: dict[str, str] = {}
        self.access: dict[str, str] = {}
        self.refresh: dict[str, str] = {}
        self.issued = 0
        self.requests: list[Seen] = []
        self.puts: list[dict] = []
        self.drift: list[str] = []
        # Faults the tests switch on.
        self.remaining: int | None = None           # requests left in the rate limit window; None: plenty
        self.fail_with: dict[str, int] = {}         # path prefix -> status, for outages and missing scopes
        self.rejection: tuple[int, dict | None] = (401, {"error": "invalid_grant"})
        self.client_error: str | None = None
        self.delay_s = 0.0
        self.on_request: Callable[[str], object] | None = None
        self.app = Starlette(routes=[
            Route("/oauth/authorize", self._authorize_page), Route("/oauth/decide", self._decide),
            Route("/api/token", self._recorded(self._token), methods=["POST"]),
            Route("/v1/{path:path}", self._recorded(self._api), methods=["GET", "POST", "PUT", "DELETE"])])

    # ---------- what a person does in Hevy ----------
    def save_workout(self, user: str, raw: dict) -> None:
        raw = {**raw, "updated_at": _now()}
        kept = [w for w in self.workouts.get(user, []) if w["id"] != raw["id"]]
        self.workouts[user] = sorted([*kept, raw], key=lambda w: w["start_time"], reverse=True)

    def delete_workout(self, user: str, workout_id: str) -> None:
        self.workouts[user] = [w for w in self.workouts[user] if w["id"] != workout_id]
        self.deleted.setdefault(user, []).append({"type": "deleted", "id": workout_id, "deleted_at": _now()})

    def revoke(self, user: str) -> None:
        self.access = {t: u for t, u in self.access.items() if u != user}
        self.refresh = {t: u for t, u in self.refresh.items() if u != user}

    def expire_access_tokens(self) -> None:
        """One hour passes."""
        self.access.clear()

    def authorize(self, url: str, user: str, allow: bool = True) -> str:
        """The consent screen. Returns the address the browser is sent back to."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["client_id"] == CLIENT_ID and query["redirect_uri"] == self.redirect_uri
        answer = {"error": "access_denied"}
        if allow:
            answer = {"code": secrets.token_urlsafe(8)}
            self.codes[answer["code"]] = user
        return f"{self.redirect_uri}?{urlencode({**answer, 'state': query['state']})}"

    def webhook(self, user: str, workout_id: str, secret: str = CLIENT_SECRET) -> tuple[bytes, dict[str, str]]:
        body = json.dumps({"type": "workout.created", "workoutId": workout_id, "userId": user}, indent=2).encode()
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return body, {"content-type": "application/json", "hevy-signature": signature}

    # ---------- hevy.com ----------
    async def _authorize_page(self, request: Request) -> Response:
        query = request.query_params
        if query.get("client_id") != CLIENT_ID or query.get("redirect_uri") != self.redirect_uri:
            return HTMLResponse("Unknown app or redirect address", 400)
        links = "".join(
            f'<p><a href="/oauth/decide?{escape(urlencode({**query, "user": user}))}">Allow as {escape(user)}</a></p>'
            for user in self.workouts)
        return HTMLResponse(f"<title>Fake Hevy</title><h1>Fake Hevy for tests</h1>{links}"
                            f'<p><a href="/oauth/decide?{escape(urlencode(dict(query)))}">Decline</a></p>')

    async def _decide(self, request: Request) -> Response:
        user = request.query_params.get("user")
        return RedirectResponse(self.authorize(str(request.url), user or "", allow=bool(user)), 302)

    async def _token(self, request: Request) -> Response:
        if request.headers.get("content-type") != "application/x-www-form-urlencoded":
            return JSONResponse({"error": "invalid_request"}, 400)
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        grant = form.get("grant_type")
        expected = {"authorization_code": "code", "refresh_token": "refresh_token"}.get(grant)
        if form.keys() != {"grant_type", expected, "client_id", "client_secret"}:
            self.drift.append(f"token request with fields {sorted(form)}")
            return JSONResponse({"error": "invalid_request"}, 400)
        if self.client_error or (form["client_id"], form["client_secret"]) != (CLIENT_ID, CLIENT_SECRET):
            return JSONResponse({"error": self.client_error or "invalid_client"}, 401)
        user = (self.codes if grant == "authorization_code" else self.refresh).pop(form[expected], None)
        if user is None:
            status, body = self.rejection
            return Response(status_code=status) if body is None else JSONResponse(body, status)
        self.issued += 1
        tokens = {"access_token": f"access-{self.issued}", "refresh_token": f"refresh-{self.issued}"}
        self.access[tokens["access_token"]] = self.refresh[tokens["refresh_token"]] = user
        profile = {} if grant == "refresh_token" else {"user_id": user, "username": f"name-{user}", "profile_pic": None}
        return JSONResponse({**tokens, "token_type": "Bearer", "expires_in": 3600, **profile})

    # ---------- api.hevyapp.com ----------
    async def _api(self, request: Request) -> Response:
        user = self.access.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        if user is None:
            return Response(status_code=401)
        body = json.loads(await request.body() or "null")
        status, answer = self._answer(user, request.method, request.path_params["path"], request.query_params, body)
        if not (status == 404 and request.path_params["path"] in PAGE_SIZES):
            self.drift += schema.response_problems(request.method, request.url.path, status, answer)
        return Response(status_code=status) if answer is None else JSONResponse(answer, status)

    def _answer(self, user: str, method: str, path: str, query: Any, body: Any) -> tuple[int, Any]:
        if path in PAGE_SIZES:
            return self._page(self._list(user, path, query), path, query)
        if path == "user/info":
            return 200, {"data": {
                "id": user, "username": f"name-{user}", "name": user, "url": f"https://hevy.com/user/{user}",
                "weight_unit": self.weight_unit.get(user, "kg"), "distance_unit": "kilometers", "is_pro": False}}
        kind, _, item_id = path.partition("/")
        if kind == "exercise_history":
            return 200, {"exercise_history": [
                {"workout_id": w["id"], "workout_title": w["title"], "workout_start_time": w["start_time"],
                 "workout_end_time": w["end_time"], "exercise_template_id": item_id, "set_type": s["type"],
                 **{k: v for k, v in s.items() if k not in ("index", "type")}}
                for w in self.workouts.get(user, []) for e in w["exercises"] if e["exercise_template_id"] == item_id
                for s in e["sets"]]}
        if kind == "exercise_templates":
            return (200, data.template(item_id)) if item_id in data.TITLES else (404, None)
        found = next((i for i in {"workouts": self.workouts, "routines": self.routines}[kind].get(user, [])
                      if i["id"] == item_id), None)
        if found is None:
            return (404, None) if kind == "workouts" else (404 if method == "PUT" else 400, {"error": "Not found"})
        if method == "PUT":
            wrong = schema.body_problems("PUT", f"/v1/{path}", body)
            self.puts.append(body)
            if wrong:
                self.drift += wrong
                return 400, {"error": wrong[0]}
            self._replace(found, body["routine"])
        return 200, copy.deepcopy({"routine": found} if kind == "routines" else found)

    def _list(self, user: str, path: str, query: Any) -> list[dict]:
        if path == "exercise_templates":
            return [data.template(t) for t in data.TITLES]
        if path != "workouts/events":
            return {"workouts": self.workouts, "routines": self.routines,
                    "body_measurements": self.weights}[path].get(user, [])
        since = datetime.fromisoformat(query.get("since", "1970-01-01T00:00:00Z"))
        events = [{"type": "updated", "workout": w} for w in self.workouts.get(user, [])] + self.deleted.get(user, [])

        def moment(event: dict) -> datetime:
            return datetime.fromisoformat(event.get("deleted_at") or event["workout"]["updated_at"])
        return sorted((e for e in events if moment(e) >= since), key=moment, reverse=True)

    @staticmethod
    def _page(items: list[dict], path: str, query: Any) -> tuple[int, Any]:
        page, size = int(query.get("page", 1)), int(query.get("pageSize", PAGE_SIZES[path]))
        if not 1 <= size <= PAGE_SIZES[path]:
            return 400, None
        count = max(1, -(-len(items) // size))
        if page > count:
            return 404, None
        key = path.rsplit("/", 1)[-1]
        return 200, {"page": page, "page_count": count, key: copy.deepcopy(items[(page - 1) * size:page * size])}

    @staticmethod
    def _replace(found: dict, sent: dict) -> None:
        """PUT replaces the whole routine. What was not sent is gone, and note ids change."""
        exercises = []
        for i, e in enumerate(sent["exercises"]):
            contents = [n["content"] for n in e["pinned_notes"]] if "pinned_notes" in e else [e.get("notes")]
            exercises.append({
                "index": i, "title": data.TITLES[e["exercise_template_id"]], "rest_seconds": e.get("rest_seconds"),
                "exercise_template_id": e["exercise_template_id"], "superset_id": e.get("superset_id"),
                **data.notes(*filter(None, contents)),
                "sets": [{**data.routine_set(j), **s, "index": j} for j, s in enumerate(e["sets"])]})
        found.update(title=sent["title"], folder_id=sent.get("folder_id"), exercises=exercises, updated_at=_now())

    # ---------- limits and the request log ----------
    def _recorded(self, handler: Callable) -> Callable:
        async def handle(request: Request) -> Response:
            await asyncio.sleep(self.delay_s)
            path = request.url.path
            if self.on_request:
                self.on_request(path)
            fault = next((status for prefix, status in self.fail_with.items() if path.startswith(prefix)), None)
            if self.remaining == 0:
                fault = 429                             # empty body, no Retry-After, as documented
            elif self.remaining is not None:
                self.remaining -= 1
            response = Response(status_code=fault) if fault else await handler(request)
            self.requests.append(Seen(request.method, path, dict(request.query_params), response.status_code))
            return response
        return handle

    @property
    def transport(self) -> httpx.ASGITransport:
        return httpx.ASGITransport(self.app)

    def paths(self) -> list[str]:
        return [r.path for r in self.requests]
