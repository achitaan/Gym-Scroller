"""HTTP for Ghost Mode. Thin: parse, call the service, answer.

Mounting in a host app: ``app.include_router(router)`` and override ``get_owner`` (return the signed-in
user's stable id, or raise 401) and, if wanted, ``get_service`` through ``app.dependency_overrides``.
CSRF protection is the host's job; ``create_app`` checks Origin instead.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

from second_attempt.contracts import ApiError
from second_attempt.ghost.contracts import (
    CompareRequest,
    Comparison,
    Corrections,
    Recording,
    RecordingAnalysis,
    RecordingMeta,
    Suggestion,
)
from second_attempt.ghost.service import GhostService, ServiceError

log = logging.getLogger(__name__)
CHUNK = 1 << 20
MAX_JSON = 1 << 20
FORM_OVERHEAD = 1 << 20  # multipart headers and the text fields
MEDIA_HEADERS = {
    "Cache-Control": "private, max-age=600",
    "X-Content-Type-Options": "nosniff",
    "Vary": "Cookie, Authorization",
    "Cross-Origin-Resource-Policy": "same-site",
}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(ApiError(code=code, message=message).model_dump(), status_code=status)


def _first_problem(errors: list[dict]) -> str:
    e = errors[0]
    where = ".".join(str(p) for p in e.get("loc", ()) if p not in ("body", "query", "path"))
    return f"{where}: {e['msg']}" if where else e["msg"]


HTTP_CODES = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}


def _http_error(e: HTTPException) -> JSONResponse:
    d = e.detail
    if isinstance(d, dict) and isinstance(d.get("code"), str) and isinstance(d.get("message"), str):
        out = _error(e.status_code, d["code"], d["message"])
    else:
        out = _error(e.status_code, HTTP_CODES.get(e.status_code, "invalid"), str(d))
    out.headers.update(e.headers or {})
    return out


def _unexpected(request: Request) -> JSONResponse:
    log.exception("%s %s failed", request.method, request.url.path)
    return _error(500, "internal", "Something went wrong on the server. Try again.")


async def _limit_json(request: Request) -> Request:
    """Read a JSON body up to MAX_JSON and hand the route a replay of it."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_JSON:
            raise ServiceError(413, "too_large", "This request is too large.")

    async def replay() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(request.scope, replay)


class MediaResponse(FileResponse):
    """FileResponse with ApiError bodies for bad or unsatisfiable ranges."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        replaced = False

        async def checked(message: Message) -> None:
            nonlocal replaced
            if message["type"] == "http.response.start" and message["status"] in (400, 416):
                replaced = True
                out = _error(message["status"], "bad_range", "That part of the file does not exist.")
                old = {k.lower(): v for k, v in message["headers"]}
                if b"content-range" in old:
                    out.headers["Content-Range"] = old[b"content-range"].decode()
                await out(scope, receive, send)
            elif not replaced:
                await send(message)

        await super().__call__(scope, receive, checked)


class ApiErrorRoute(APIRoute):
    """Errors become ApiError JSON on these routes only, whatever handlers the host app has."""

    def get_route_handler(self) -> Callable:
        inner = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                if "multipart/form-data" not in request.headers.get("content-type", ""):
                    if request.method in ("POST", "PUT", "PATCH"):
                        request = await _limit_json(request)
                return await inner(request)
            except ServiceError as e:
                return _error(e.status, e.code, e.message)
            except RequestValidationError as e:
                return _error(422, "invalid", _first_problem(e.errors()))
            except HTTPException as e:
                return _http_error(e)
            except ClientDisconnect:
                return _error(400, "cancelled", "The request was cancelled.")
            except Exception:
                return _unexpected(request)

        return handler


_service: GhostService | None = None
_service_lock = threading.Lock()


def get_service() -> GhostService:
    global _service
    with _service_lock:
        if _service is None:
            _service = GhostService()
        return _service


def close_service() -> None:
    global _service
    with _service_lock:
        if _service is not None:
            _service.close()
            _service = None


def get_owner() -> str:
    """Standalone use has one local user. A host app MUST override this."""
    return "local"


Service = Annotated[GhostService, Depends(get_service)]
Owner = Annotated[str, Depends(get_owner)]

ERRORS = {s: {"model": ApiError} for s in (404, 409, 422)}
router = APIRouter(prefix="/api/ghost", tags=["ghost"], route_class=ApiErrorRoute, responses=ERRORS)


@router.get("/health")
def health(service: Service, owner: Owner) -> dict:
    return service.health(owner)


UPLOAD_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["consent", "meta", "file"],
                    "properties": {
                        "consent": {
                            "type": "string",
                            "enum": ["true"],
                            "description": "The user agreed to send this video to the server",
                        },
                        "meta": {"type": "string", "description": "RecordingMeta as a JSON string"},
                        "file": {"type": "string", "format": "binary"},
                    },
                }
            }
        },
    }
}


@router.post("/recordings", status_code=202, openapi_extra=UPLOAD_SCHEMA)
async def upload(request: Request, service: Service, owner: Owner) -> Recording:
    """The video is stored on this server's disk only, and only with the user's explicit consent."""
    limit = service.max_upload_bytes
    too_big = ServiceError(
        413, "too_large", f"This file is larger than {limit >> 20} MB. Trim the clip first."
    )
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise ServiceError(415, "invalid", "Send multipart/form-data with 'consent', 'meta' and 'file'.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + FORM_OVERHEAD:
        raise too_big

    async def limited() -> AsyncIterator[bytes]:  # the header may be missing or a lie: count
        seen = 0
        async for chunk in request.stream():
            seen += len(chunk)
            if seen > limit + FORM_OVERHEAD:
                raise too_big
            yield chunk

    try:
        form = await MultiPartParser(request.headers, limited(), max_files=1, max_fields=8).parse()
    except (MultiPartException, MultipartParseError, KeyError):
        raise ServiceError(422, "invalid", "The upload is malformed or incomplete.") from None
    except ClientDisconnect:
        raise ServiceError(400, "cancelled", "The upload was cancelled.") from None
    tmp = service.store.incoming / secrets.token_hex(12)
    try:
        if form.get("consent") != "true":
            raise ServiceError(
                422,
                "consent_required",
                "Ghost Mode has to send this video to your Second Attempt "
                "server. Agree to that first; nothing was kept.",
            )
        file, raw = form.get("file"), form.get("meta")
        if not isinstance(file, UploadFile) or not isinstance(raw, str):
            raise ServiceError(422, "invalid", "Both 'file' (the video) and 'meta' are required.")
        if (file.size or 0) > limit:
            raise too_big
        try:
            meta = RecordingMeta.model_validate_json(raw)
        except ValidationError as e:
            raise ServiceError(422, "invalid", _first_problem(e.errors())) from None

        def store() -> Recording:
            with tmp.open("xb") as out:
                while chunk := file.file.read(CHUNK):
                    out.write(chunk)
            return service.add(owner, meta, tmp)

        return await run_in_threadpool(store)
    finally:
        await form.close()
        tmp.unlink(missing_ok=True)


@router.get("/recordings")
def recordings(service: Service, owner: Owner) -> list[Recording]:
    return service.list(owner)


@router.get("/recordings/{rec_id}")
def recording(rec_id: str, service: Service, owner: Owner) -> Recording:
    return service.get(owner, rec_id)


@router.patch("/recordings/{rec_id}")
def edit_recording(rec_id: str, meta: RecordingMeta, service: Service, owner: Owner) -> Recording:
    return service.edit_meta(owner, rec_id, meta)


@router.delete("/recordings/{rec_id}", status_code=204)
def delete_recording(rec_id: str, service: Service, owner: Owner) -> None:
    service.delete(owner, rec_id)


@router.head("/recordings/{rec_id}/video", include_in_schema=False)
@router.get("/recordings/{rec_id}/video", response_class=FileResponse)
def video(rec_id: str, service: Service, owner: Owner) -> MediaResponse:
    # FileResponse implements 206, 416, suffix ranges and If-Range.
    return MediaResponse(
        service.file(owner, rec_id, "video.mp4"), media_type="video/mp4", headers=MEDIA_HEADERS
    )


@router.get("/recordings/{rec_id}/poster", response_class=FileResponse)
def poster(rec_id: str, service: Service, owner: Owner) -> MediaResponse:
    return MediaResponse(
        service.file(owner, rec_id, "poster.jpg"), media_type="image/jpeg", headers=MEDIA_HEADERS
    )


@router.get("/recordings/{rec_id}/analysis", response_model=RecordingAnalysis)
def analysis(rec_id: str, service: Service, owner: Owner) -> Response:
    # Already validated contracts: serialise once instead of validating thousands of points again.
    return Response(service.analysis(owner, rec_id).model_dump_json(), media_type="application/json")


@router.put("/recordings/{rec_id}/corrections", status_code=202)
def correct(rec_id: str, corrections: Corrections, service: Service, owner: Owner) -> Recording:
    return service.correct(owner, rec_id, corrections)


@router.get("/suggestions")
def suggestions(subject: str, rep: int, service: Service, owner: Owner) -> list[Suggestion]:
    return service.suggestions(owner, subject, rep)


@router.post("/compare", response_model=Comparison)
def compare(request: CompareRequest, service: Service, owner: Owner) -> Response:
    return Response(service.compare(owner, request).model_dump_json(), media_type="application/json")


@router.post("/demo")
def load_demo(service: Service, owner: Owner) -> list[Recording]:
    return service.load_demo(owner)


# ---------- standalone ----------
LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]
LOCAL_ORIGIN = re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?")


def create_app() -> FastAPI:
    """Single user, localhost only. There is no sign-in, so other sites must not be able to reach it."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(app.dependency_overrides.get(get_service, get_service))  # resume queued work
        yield
        await run_in_threadpool(close_service)

    app = FastAPI(title="Second Attempt: Ghost Mode", lifespan=lifespan)

    @app.middleware("http")
    async def same_machine_only(request: Request, call_next: Callable) -> Response:
        # CORS stops other sites from reading answers, not from sending uploads or deletes.
        origin = request.headers.get("origin")
        if (
            origin
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and not LOCAL_ORIGIN.fullmatch(origin)
            and urlsplit(origin).netloc != request.headers.get("host")
        ):
            return _error(403, "forbidden", "Requests from other sites are not allowed.")
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, e: HTTPException) -> Response:
        return _http_error(e)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, _: Exception) -> Response:
        return _unexpected(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=LOCAL_ORIGIN.pattern,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)
    app.include_router(router)
    return app
