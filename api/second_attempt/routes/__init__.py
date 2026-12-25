from fastapi import APIRouter

from . import account, analyses, experiments, proposals, training, webhook

api = APIRouter(prefix="/api")
for module in (account, training, analyses, experiments, proposals, webhook):
    api.include_router(module.router)
