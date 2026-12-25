from fastapi import APIRouter

from . import account, ai, analyses, calls, experiments, proposals, training, webhook

api = APIRouter(prefix="/api")
for module in (account, training, analyses, experiments, proposals, webhook, ai, calls):
    api.include_router(module.router)
