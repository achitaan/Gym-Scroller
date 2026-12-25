from __future__ import annotations


class ServiceError(Exception):
    """An error whose message is safe and useful to show to the user."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Cancelled(Exception):
    """The recording was deleted, or newer corrections made this job obsolete."""


def not_found() -> ServiceError:
    # Same answer for "does not exist" and "belongs to someone else".
    return ServiceError(404, "not_found", "That recording does not exist or was deleted.")
