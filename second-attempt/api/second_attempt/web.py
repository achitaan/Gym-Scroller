"""Serves the built web app: hashed assets forever, everything else revalidated, unknown paths to index.html."""
from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from .errors import not_found

for extension, kind in {".wasm": "application/wasm", ".mjs": "text/javascript", ".js": "text/javascript",
                        ".onnx": "application/octet-stream", ".task": "application/octet-stream",
                        ".webmanifest": "application/manifest+json", ".woff2": "font/woff2"}.items():
    mimetypes.add_type(kind, extension)

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"


def mount_web(app: FastAPI, dist: Path) -> None:
    root = dist.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise not_found("This address")
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            hashed = target.is_relative_to(root / "assets")
            return FileResponse(target, headers={"Cache-Control": IMMUTABLE if hashed else REVALIDATE})
        index = root / "index.html"
        if Path(path).suffix or not index.is_file():        # a missing file must not come back as HTML
            raise not_found("This page")
        return FileResponse(index, headers={"Cache-Control": REVALIDATE})
