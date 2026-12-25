"""Ghost Mode service layer: storage, ingest, background processing, suggestions, demo data."""

from second_attempt.ghost.service.app import GhostService, Pipeline
from second_attempt.ghost.service.errors import ServiceError
from second_attempt.ghost.service.store import Store

__all__ = ["GhostService", "Pipeline", "ServiceError", "Store"]
