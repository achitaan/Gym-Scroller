"""An AI app, by hand, so that it can also send what a good app would not."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx

CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CHATGPT = "https://chatgpt.com/connector/oauth/abc123"
MCP_HEADERS = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}


def query(address: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(address).query, keep_blank_values=True).items()}


class App:
    def __init__(self, harness, redirect: str = CLAUDE):
        self.http, self.redirect, self.resource = harness.browser(), redirect, harness.services.settings.mcp_url
        self.info: dict = {}
        self.verifier = secrets.token_urlsafe(48)
        self.tokens: dict = {}

    async def register(self, **metadata) -> httpx.Response:
        body = {"client_name": "Claude", "redirect_uris": [self.redirect], "token_endpoint_auth_method": "none"}
        response = await self.http.post("/register", json={**body, **metadata})
        if response.status_code == 201:
            self.info = response.json()
        return response

    async def authorize(self, browser, method: str = "GET", **changes) -> httpx.Response:
        digest = hashlib.sha256(self.verifier.encode()).digest()
        params = {"response_type": "code", "client_id": self.info.get("client_id"), "redirect_uri": self.redirect,
                  "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="), "state": "s t&ate",
                  "code_challenge_method": "S256", "resource": self.resource, **changes}
        sent = {k: v for k, v in params.items() if v is not None}
        return await browser.request(method, "/authorize", **{"params" if method == "GET" else "data": sent})

    async def ask(self, browser, **changes) -> str:
        """The id of the request, as the consent page finds it in its address."""
        if not self.info:
            await self.register()
        sent = await self.authorize(browser, **changes)
        assert sent.status_code == 302, sent.text
        assert urlsplit(sent.headers["location"]).path == "/connect-ai", sent.headers["location"]
        return query(sent.headers["location"])["request"]

    async def allowed(self, browser, training: bool = False, **changes) -> str:
        """The code after the user said yes."""
        request = await self.ask(browser, **changes)
        answer = await browser.post(f"/api/ai/requests/{request}/approve", json={"share_training": training})
        assert answer.status_code == 200, answer.text
        back = answer.json()["redirect_to"]
        assert back.startswith(self.redirect)
        return query(back)["code"]

    async def token(self, **form) -> httpx.Response:
        secret = {"client_secret": self.info["client_secret"]} if self.info.get("client_secret") else {}
        response = await self.http.post("/token", data={"client_id": self.info["client_id"], **secret, **form})
        assert response.headers["cache-control"] == "no-store" and "set-cookie" not in response.headers
        return response

    async def redeem(self, code: str, **changes) -> httpx.Response:
        response = await self.token(**{"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect,
                                       "code_verifier": self.verifier, "resource": self.resource, **changes})
        if response.status_code == 200:
            self.tokens = response.json()
        return response

    async def refresh(self, token: str | None = None, **changes) -> httpx.Response:
        return await self.token(grant_type="refresh_token", refresh_token=token or self.tokens["refresh_token"],
                                **changes)

    async def connect(self, browser, training: bool = False, **changes) -> App:
        redeemed = await self.redeem(await self.allowed(browser, training, **changes))
        assert redeemed.status_code == 200, redeemed.text
        return self

    async def call(self, token: str | None = None, tool: str = "who") -> httpx.Response:
        token = token or self.tokens["access_token"]
        return await self.http.post("/mcp", headers={**MCP_HEADERS, "authorization": f"Bearer {token}"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {}}})

    async def who(self, token: str | None = None) -> dict:
        response = await self.call(token)
        assert response.status_code == 200, response.text
        return json.loads(response.json()["result"]["content"][0]["text"])
