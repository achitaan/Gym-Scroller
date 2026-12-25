from __future__ import annotations

import json
import logging
import re

from fastapi import APIRouter, BackgroundTasks, Request
from sqlalchemy import select

from ..errors import AppError, invalid
from ..security import webhook_signature_ok
from ..storage.models import User
from .deps import Db, Services, Svc

router = APIRouter()
log = logging.getLogger(__name__)
WORKOUT_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


async def _fetch(svc: Services, user_id: str, workout_id: str) -> None:
    try:
        await svc.sync.one_workout(user_id, workout_id)
    except AppError as error:       # the next sync picks the workout up from the event feed
        log.warning("Webhook workout not fetched: %s", error.code)


@router.post("/hevy/webhook")
async def webhook(request: Request, tasks: BackgroundTasks, svc: Svc, db: Db) -> dict[str, bool]:
    """Hevy waits 5 seconds, so the workout is fetched after answering."""
    body = await request.body()
    if not webhook_signature_ok(svc.settings.hevy_client_secret, body, request.headers.get("hevy-signature")):
        raise AppError(401, "bad_signature", "The signature does not match.")
    try:
        event = json.loads(body)
        kind, workout_id, hevy_user = event["type"], event["workoutId"], event["userId"]
    except (ValueError, KeyError, TypeError) as error:
        raise invalid("This is not a Hevy webhook event.") from error
    if kind == "workout.created" and isinstance(workout_id, str) and WORKOUT_ID.fullmatch(workout_id):
        user_id = await db.scalar(select(User.id).where(User.hevy_user_id == str(hevy_user)))
        if user_id:
            tasks.add_task(_fetch, svc, user_id, workout_id)
    return {"ok": True}
