"""Serves the built web app: hashed assets forever, everything else revalidated, unknown paths to index.html."""
from __future__ import annotations

import hashlib
import html
import mimetypes
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from .errors import not_found

for extension, kind in {".wasm": "application/wasm", ".mjs": "text/javascript", ".js": "text/javascript",
                        ".onnx": "application/octet-stream", ".task": "application/octet-stream",
                        ".webmanifest": "application/manifest+json", ".woff2": "font/woff2"}.items():
    mimetypes.add_type(kind, extension)

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
PREVIEW = "/link-preview.png"
COMPRESSED = {"br": ".br", "gzip": ".gz"}       # best first; `npm run build` writes these copies next to each file


@lru_cache(maxsize=1024)
def _digest(file: Path, _modified: int, _size: int) -> str:
    """Of the content, not the date: a redeploy must not make phones download unchanged models again."""
    with file.open("rb") as opened:
        return hashlib.file_digest(opened, "sha256").hexdigest()[:32]


@lru_cache(maxsize=4)
def _page(file: Path, _modified: int, public_url: str) -> tuple[bytes, str]:
    """index.html and its tag. Services that preview links need the full address of the picture."""
    address = html.escape(f"{public_url.rstrip('/')}{PREVIEW}")
    page = file.read_text("utf-8").replace(f'content="{PREVIEW}"', f'content="{address}"').encode()
    return page, f'"{hashlib.sha256(page).hexdigest()[:32]}"'


def _accepted(header: str) -> set[str]:
    offers = (offer.partition(";") for offer in header.replace(" ", "").lower().split(","))
    return {name for name, _, weight in offers if weight.rstrip("0.") != "q="}


def _unchanged(request: Request, tag: str) -> bool:
    known = {t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")}
    return tag in known or "*" in known


def _serve(request: Request, file: Path, cache: str) -> Response:
    """A compressed copy if the browser takes one. Byte ranges (video seeking) always count in the plain file."""
    copy, encoding = file, None
    if "range" not in request.headers:
        accepted = _accepted(request.headers.get("accept-encoding", ""))
        copies = ((name, file.with_name(file.name + suffix)) for name, suffix in COMPRESSED.items() if name in accepted)
        encoding, copy = next(((name, path) for name, path in copies if path.is_file()), (None, file))
    stat = file.stat()
    tag = f'"{_digest(file, stat.st_mtime_ns, stat.st_size)}{f"-{encoding}" if encoding else ""}"'
    headers = {"Cache-Control": cache, "ETag": tag, "Vary": "Accept-Encoding"}
    if _unchanged(request, tag):
        return Response(status_code=304, headers=headers)
    if encoding:
        headers["Content-Encoding"] = encoding
    return FileResponse(copy, headers=headers, media_type=mimetypes.guess_type(file.name)[0])


def mount_web(app: FastAPI, dist: Path) -> None:
    root = dist.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request) -> Response:       # not async: reading and hashing files may block
        if path == "api" or path.startswith("api/") or "\0" in path:
            raise not_found("This address")
        target = (root / path).resolve()
        index = root / "index.html"
        if path and target != index and target.is_relative_to(root) and target.is_file():
            return _serve(request, target, IMMUTABLE if target.is_relative_to(root / "assets") else REVALIDATE)
        # A missing file must not come back as HTML.
        if (target != index and Path(path).suffix) or not index.is_file():
            raise not_found("This page")
        page, tag = _page(index, index.stat().st_mtime_ns, app.state.services.settings.public_url)
        headers = {"Cache-Control": REVALIDATE, "ETag": tag, "Vary": "Accept-Encoding"}
        if _unchanged(request, tag):
            return Response(status_code=304, headers=headers)
        return HTMLResponse(page, headers=headers)
