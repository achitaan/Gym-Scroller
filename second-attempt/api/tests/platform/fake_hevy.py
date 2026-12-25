"""An in-memory Hevy that behaves as developers.hevy.com documents: rotating refresh tokens, pages, events, PUT."""
from __future__ import annotations

import asyncio
import copy
import json
from urllib.parse import parse_qs

import httpx

CLIENT_ID, CLIENT_SECRET = "client-id", "client-secret"
UPDATED = "2026-12-01T10:00:00Z"


def raw_workout(workout_id: str, day: int = 1, weight: float = 100.0) -> dict:
    return {
        "id": workout_id, "title": "Leg day", "routine_id": None, "description": "",
        "start_time": f"2026-11-{day:02d}T17:00:00+00:00", "end_time": f"2026-11-{day:02d}T18:00:00+00:00",
        "updated_at": UPDATED, "created_at": UPDATED, "media": [],
        "is_private": False,      # not in the documented schema: unknown fields must not break us
        "exercises": [{
            "index": 0, "title": "Squat (Barbell)", "notes": "a\nb", "exercise_template_id": "D04AC939",
            "superset_id": None, "pinned_notes": [{"id": "n1", "content": "a"}, {"id": "n2", "content": "b"}],
            "sets": [{"index": 0, "type": "normal", "weight_kg": weight, "reps": 5, "rpe": 8, "custom_metric": None},
                     {"index": 1, "type": "myo", "weight_kg": weight, "reps": 3}]}]}


def raw_routine(routine_id: str = "r1") -> dict:
    return {
        "id": routine_id, "title": "Squat day", "folder_id": 42, "updated_at": UPDATED, "created_at": UPDATED,
        "exercises": [
            {"index": 0, "title": "Squat (Barbell)", "rest_seconds": 180, "notes": "Stay tight\nFilm it",
             "pinned_notes": [{"id": "p1", "content": "Stay tight", "created_at": UPDATED},
                              {"id": "p2", "content": "Film it", "created_at": UPDATED}],
             "exercise_template_id": "D04AC939", "superset_id": None,
             "sets": [{"index": 0, "type": "warmup", "weight_kg": 60, "reps": 5, "rep_range": None,
                       "distance_meters": None, "duration_seconds": None, "custom_metric": None},
                      {"index": 1, "type": "normal", "weight_kg": 142.88, "reps": None,
                       "rep_range": {"start": 3, "end": 5}, "distance_meters": None, "duration_seconds": None,
                       "custom_metric": None},
                      {"index": 2, "type": "normal", "weight_kg": 120, "reps": 5}]},
            {"index": 1, "title": "Stair Machine", "rest_seconds": 0, "notes": None, "pinned_notes": [],
             "exercise_template_id": "STAIR", "superset_id": 1,
             "sets": [{"index": 0, "type": "normal", "weight_kg": None, "reps": None, "rep_range": None,
                       "distance_meters": None, "duration_seconds": 600, "custom_metric": 55}]},
            {"index": 2, "title": "Plank", "rest_seconds": None, "notes": "old style", "exercise_template_id": "PLANK",
             "superset_id": 1, "sets": [{"index": 0, "type": "failure", "duration_seconds": 45}]},
        ]}


class FakeHevy:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.codes: dict[str, str] = {}                 # authorization code -> hevy user id
        self.refresh: dict[str, str] = {}               # live refresh token -> user
        self.access: dict[str, str] = {}
        self.workouts: dict[str, list[dict]] = {}
        self.events: dict[str, list[dict]] = {}
        self.routines: dict[str, list[dict]] = {}
        self.weights: dict[str, list[dict]] = {}
        self.weight_unit = "kg"
        self.issued = 0
        self.fail_with: dict[str, int] = {}             # path prefix -> status
        self.fail_pages: dict[int, int] = {}            # page number -> status
        self.client_error: str | None = None
        self.puts: list[dict] = []

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]

    def _issue(self, user: str) -> dict:
        self.issued += 1
        access, refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        self.access[access], self.refresh[refresh] = user, user
        return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": 3600}

    def revoke(self, user: str) -> None:
        self.access = {t: u for t, u in self.access.items() if u != user}
        self.refresh = {t: u for t, u in self.refresh.items() if u != user}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        await asyncio.sleep(0)
        for prefix, status in self.fail_with.items():
            if request.url.path.startswith(prefix):
                return httpx.Response(status)
        if request.url.host == "hevy.com":
            return self._token(request)
        user = self.access.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        if user is None:
            return httpx.Response(401, json={"error": "Unauthorized"})
        return self._api(request, user)

    def _token(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert "redirect_uri" not in form
        if self.client_error or form["client_secret"] != CLIENT_SECRET:
            return httpx.Response(401, json={"error": self.client_error or "invalid_client"})
        if form["grant_type"] == "authorization_code":
            user = self.codes.pop(form["code"], None)
            if user:
                return httpx.Response(200, json={**self._issue(user), "user_id": user, "username": f"name-{user}",
                                                 "profile_pic": None})
        else:
            user = self.refresh.pop(form["refresh_token"], None)
            if user:
                return httpx.Response(200, json=self._issue(user))
        return httpx.Response(401, json={"error": "invalid_grant"})

    def _api(self, request: httpx.Request, user: str) -> httpx.Response:
        path, query = request.url.path.removeprefix("/v1/"), request.url.params
        lists = {"workouts": self.workouts, "routines": self.routines, "body_measurements": self.weights}
        if path == "user/info":
            return httpx.Response(200, json={"data": {"id": user, "weight_unit": self.weight_unit}})
        if path == "exercise_templates":
            items = [{"id": "D04AC939", "title": "Squat (Barbell)", "type": "weight_reps", "equipment": "barbell",
                      "primary_muscle_group": "quadriceps", "secondary_muscle_groups": [], "is_custom": False,
                      "thumbnail_url": None},
                     {"id": "PAUSE", "title": "Pause Squat (Barbell)", "type": "weight_reps", "equipment": "barbell"}]
            return self._page(items, query, "exercise_templates", 100)
        if path in lists:
            return self._page(lists[path].get(user, []), query, path, 10)
        if path == "workouts/events":
            return self._page(self.events.get(user, []), query, "events", 10)
        kind, _, item_id = path.partition("/")
        if kind == "exercise_history":
            return httpx.Response(200, json={"exercise_history": [
                {"workout_id": "old", "workout_title": "Leg day", "workout_start_time": "2019-01-01T10:00:00Z",
                 "exercise_template_id": item_id, "weight_kg": 100, "reps": 1, "rpe": 10, "set_type": "normal"},
                {"workout_id": "old", "workout_title": "Leg day", "workout_start_time": "2019-01-01T10:00:00Z",
                 "exercise_template_id": item_id, "weight_kg": 60, "reps": 5, "rpe": None, "set_type": "warmup"}]})
        found = next((i for i in lists[kind].get(user, []) if i["id"] == item_id), None)
        if found is None:
            return httpx.Response(404)
        if request.method == "PUT":
            body = json.loads(request.content)["routine"]
            self.puts.append(body)
            self._replace_routine(found, body)
        return httpx.Response(200, json=copy.deepcopy({"routine": found} if kind == "routines" else found))

    @staticmethod
    def _replace_routine(found: dict, body: dict) -> None:
        titles = {e["exercise_template_id"]: e["title"] for e in found["exercises"]} | {
            "PAUSE": "Pause Squat (Barbell)"}
        exercises = []
        for i, exercise in enumerate(body["exercises"]):
            contents = [n["content"] for n in exercise.get("pinned_notes") or []] or (
                [exercise["notes"]] if exercise.get("notes") else [])
            exercises.append({**exercise, "index": i, "title": titles[exercise["exercise_template_id"]],
                              "notes": "\n".join(contents) or None,
                              "pinned_notes": [{"id": f"new{i}{j}", "content": c} for j, c in enumerate(contents)]})
        found.update(title=body["title"], folder_id=body["folder_id"], exercises=exercises,
                     updated_at="2026-12-02T10:00:00Z")

    def _page(self, items: list[dict], query: httpx.QueryParams, key: str, largest: int) -> httpx.Response:
        page, size = int(query.get("page", 1)), int(query.get("pageSize", largest))
        if size > largest or page in self.fail_pages:
            return httpx.Response(self.fail_pages.get(page, 400))
        count = max(1, -(-len(items) // size))
        return httpx.Response(200, json={"page": page, "page_count": count, key: items[(page - 1) * size:page * size]})
