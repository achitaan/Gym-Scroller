"""Errors that reach the browser as an ApiError body."""


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class NotSignedIn(AppError):
    def __init__(self) -> None:
        super().__init__(401, "not_signed_in", "Connect Hevy or open the demo first.")


class HevyKeyLost(AppError):
    """The stored tokens were encrypted with a key this server no longer has. The user's data stays."""

    def __init__(self) -> None:
        super().__init__(409, "hevy_key_lost", "This server can no longer open your Hevy connection. Connect Hevy "
                                               "again to continue. Nothing you stored here is lost.")


class HevyDisconnected(AppError):
    def __init__(self) -> None:
        super().__init__(401, "hevy_disconnected",
                         "Hevy no longer accepts this connection, so your data was deleted here. "
                         "Connect again to continue.")


class HevyRateLimited(AppError):
    def __init__(self) -> None:
        super().__init__(503, "hevy_rate_limited", "Hevy is limiting requests right now. Try again in a few minutes.")


class HevyUnavailable(AppError):
    def __init__(self, message: str = "Hevy did not answer. Try again in a moment.") -> None:
        super().__init__(502, "hevy_unavailable", message)


class HevyRejected(AppError):
    """Hevy answered with a 4xx that is not about authentication or limits."""

    def __init__(self, upstream_status: int) -> None:
        self.upstream_status = upstream_status
        if upstream_status == 403:
            super().__init__(403, "hevy_forbidden", "Hevy did not grant access to this part of your account.")
        elif upstream_status == 404:
            super().__init__(404, "hevy_not_found", "This item no longer exists in Hevy.")
        else:
            super().__init__(502, "hevy_rejected", "Hevy did not accept this request. Nothing was changed.")


def not_found(what: str) -> AppError:
    return AppError(404, "not_found", f"{what} was not found.")


def invalid(message: str) -> AppError:
    return AppError(422, "invalid", message)
