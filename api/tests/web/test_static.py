"""How the built web app is delivered: compressed copies, revalidation and byte ranges."""
from __future__ import annotations

import gzip
import os

import httpx
import pytest

from second_attempt.config import Settings
from second_attempt.main import create_app

SCRIPT = b"export const plates = [25, 20, 15, 10, 5];\n" * 200
VIDEO = bytes(range(256)) * 40
PAGE = '<html><meta property="og:image" content="/link-preview.png" />app</html>'
PUBLIC_URL = "https://lift.example"
STAND_IN_BROTLI = b"brotli copy written by the build"        # the server passes it on unread


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    for folder in ("assets", "models", "demo"):
        (root / folder).mkdir(parents=True)
    (root / "index.html").write_text(PAGE)
    (root / "assets" / "app-1.js").write_bytes(SCRIPT)
    (root / "assets" / "app-1.js.br").write_bytes(STAND_IN_BROTLI)
    (root / "assets" / "app-1.js.gz").write_bytes(gzip.compress(SCRIPT))
    (root / "models" / "pose.task").write_bytes(VIDEO)
    (root / "demo" / "squat.webm").write_bytes(VIDEO)
    return root


@pytest.fixture
async def browser(dist, tmp_path):
    app = create_app(Settings(_env_file=None, web_dist=str(dist), public_url=PUBLIC_URL,
                              database_url=f"sqlite+aiosqlite:///{tmp_path}/unused.db"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield client


async def raw(browser: httpx.AsyncClient, path: str, **headers: str) -> tuple[httpx.Response, bytes]:
    async with browser.stream("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()}) as response:
        return response, b"".join([chunk async for chunk in response.aiter_raw()])


@pytest.mark.parametrize(("offer", "encoding", "body"), [
    ("gzip, deflate, br", "br", STAND_IN_BROTLI), ("gzip;q=1.0, br;q=0", "gzip", None), ("identity", None, SCRIPT)])
async def test_the_best_copy_the_browser_accepts(browser, offer, encoding, body):
    response, received = await raw(browser, "/assets/app-1.js", accept_encoding=offer)
    assert response.headers.get("content-encoding") == encoding
    assert received == body if body else gzip.decompress(received) == SCRIPT
    assert int(response.headers["content-length"]) == len(received)
    assert response.headers["content-type"].startswith("text/javascript")
    assert "Accept-Encoding" in response.headers["vary"]
    assert "immutable" in response.headers["cache-control"]


async def test_each_encoding_has_its_own_tag(browser):
    offers = ("br", "gzip", "identity")
    tags = {(await raw(browser, "/assets/app-1.js", accept_encoding=o))[0].headers["etag"] for o in offers}
    assert len(tags) == 3


async def test_an_unchanged_model_is_not_downloaded_twice(browser, dist):
    first = await browser.get("/models/pose.task")
    model = dist / "models" / "pose.task"
    os.utime(model, (1, 1))                                     # a redeploy writes the same bytes with another date
    again, body = await raw(browser, "/models/pose.task", if_none_match=f'W/{first.headers["etag"]}')
    assert (again.status_code, body) == (304, b"")
    assert again.headers["etag"] == first.headers["etag"] and again.headers["cache-control"] == "no-cache"

    model.write_bytes(VIDEO[::-1])
    changed = await browser.get("/models/pose.task", headers={"if-none-match": first.headers["etag"]})
    assert changed.status_code == 200 and changed.content == VIDEO[::-1]


async def test_seeking_in_a_video(browser):
    whole = await browser.get("/demo/squat.webm")
    assert whole.headers["accept-ranges"] == "bytes" and whole.headers["content-type"] == "video/webm"
    part = await browser.get("/demo/squat.webm", headers={"range": "bytes=100-299", "if-range": whole.headers["etag"]})
    assert part.status_code == 206 and part.content == VIDEO[100:300]
    assert part.headers["content-range"] == f"bytes 100-299/{len(VIDEO)}"
    assert (await browser.get("/demo/squat.webm", headers={"range": "bytes=99999-"})).status_code == 416
    stale = await browser.get("/demo/squat.webm", headers={"range": "bytes=100-299", "if-range": '"older"'})
    assert stale.status_code == 200 and stale.content == VIDEO


async def test_a_range_counts_in_the_plain_file_even_when_a_compressed_copy_exists(browser):
    response, received = await raw(browser, "/assets/app-1.js", accept_encoding="br, gzip", range="bytes=0-9")
    assert response.status_code == 206 and "content-encoding" not in response.headers
    assert received == SCRIPT[:10]


async def test_pages_and_missing_files(browser):
    page = await browser.get("/film/some-id")
    assert page.text == '<html><meta property="og:image" content="https://lift.example/link-preview.png" />app</html>'
    assert (await browser.get("/index.html")).text == page.text
    assert page.headers["cache-control"] == "no-cache"
    assert (await browser.get("/film/some-id", headers={"if-none-match": page.headers["etag"]})).status_code == 304
    assert (await browser.get("/assets/app-0.js")).status_code == 404
    assert (await browser.get("/api/nothing")).status_code == 404


async def test_a_null_byte_in_the_address_is_not_a_crash(browser):
    assert (await browser.get("/%00")).status_code == 404
