"""The fake Hevy on a port, for the browser test: python -m tests.fake_hevy --port 8971 --app http://localhost:8961

`POST /test/<action>` plays the person or the server operator. Never part of the product or its image.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime

import httpx
import uvicorn
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import data
from .server import FakeHevy


def build(app_url: str) -> FakeHevy:
    hevy = FakeHevy(redirect_uri=f"{app_url}/api/auth/hevy/callback")
    now = datetime.now(UTC)
    hevy.workouts = {"pounds": data.history(600, now, "p-"), "kilos": data.history(12, now, "k-")}
    hevy.weight_unit = {"pounds": "lbs", "kilos": "kg"}
    for user in hevy.workouts:
        hevy.routines[user] = [data.routine(f"{user}-routine")]
        hevy.weights[user] = [data.body_measurement(now.date().isoformat(), 90.718474)]

    async def act(request: Request) -> Response:
        action, body = request.path_params["action"], await request.json()
        if action == "limit":
            hevy.remaining = body["remaining"]
        elif action == "expire":
            hevy.expire_access_tokens()
        elif action == "revoke":
            hevy.revoke(body["user"])
        elif action == "slow":
            hevy.delay_s = body["seconds"]
        elif action == "log":
            hevy.save_workout(body["user"], data.simple_workout(body["id"], weight=185) | {
                "start_time": datetime.now(UTC).isoformat()})
            content, headers = hevy.webhook(body["user"], body["id"], **body.get("signing", {}))
            async with httpx.AsyncClient() as http:
                sent = await http.post(f"{app_url}/api/hevy/webhook", content=content, headers=headers)
            return JSONResponse({"status": sent.status_code})
        elif action == "state":
            return JSONResponse({
                "drift": hevy.drift, "puts": hevy.puts, "routines": hevy.routines,
                "requests": [[r.method, r.path, r.query, r.status] for r in hevy.requests],
                "secrets": [*hevy.access, *hevy.refresh]})
        else:
            return Response(status_code=404)
        return JSONResponse({})

    hevy.app.router.routes.append(Route("/test/{action}", act, methods=["POST"]))
    return hevy


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8971)
    parser.add_argument("--app", default="http://localhost:8961")
    options = parser.parse_args()
    uvicorn.run(build(options.app).app, port=options.port, log_level="warning")
