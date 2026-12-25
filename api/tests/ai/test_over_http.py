"""The whole way once: sign in as an AI app does, then call tools over HTTP on the real app."""
from __future__ import annotations

from ..platform.ai_app import CHATGPT, MCP_HEADERS, App


async def ask(app: App, method: str, **params) -> dict:
    response = await app.http.post("/mcp", headers={
        **MCP_HEADERS, "authorization": f"Bearer {app.tokens['access_token']}"}, json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert response.status_code == 200, response.text
    return response.json()["result"]


async def test_claude_reads_a_set_and_leaves_a_note(lifter):
    claude = await App(lifter.harness).connect(lifter.browser, training=True)
    hello = await ask(claude, "initialize", protocolVersion="2025-06-18", capabilities={},
                      clientInfo={"name": "Claude", "version": "1"})
    assert "Call overview first" in hello["instructions"] and hello["serverInfo"]["title"] == "Second Attempt"
    seen = await ask(claude, "tools/call", name="overview", arguments={})
    [filmed] = seen["structuredContent"]["newest_filmed_sets"]
    assert filmed["load"] == "183.7 kg"
    note = await ask(claude, "tools/call", name="leave_note", arguments={
        "title": "Sticking point", "body": "The bar stopped {1} of the way up.",
        "evidence": [f"set:{filmed['set_id']}/rep:4/sticking_height"]})
    assert not note.get("isError"), note
    [stored] = (await lifter.browser.get("/api/ai")).json()["notes"]
    assert (stored["author"], stored["author_kind"], stored["analysis_id"]) == ("Claude", "claude", "mine")


async def test_chatgpt_gets_film_only_and_nothing_after_it_is_disconnected(lifter):
    chatgpt = await App(lifter.harness, CHATGPT).connect(lifter.browser)
    seen = await ask(chatgpt, "tools/call", name="get_filmed_set", arguments={"set_id": "mine"})
    assert "183.7" not in str(seen) and "39.4 ± 2.0%" in str(seen)
    refused = await ask(chatgpt, "tools/call", name="lift_progress", arguments={"lift": "squat"})
    assert refused["isError"] and "Hevy" in refused["content"][0]["text"]
    [connection] = (await lifter.browser.get("/api/ai")).json()["connections"]
    assert (await lifter.browser.delete(f"/api/ai/connections/{connection['id']}")).status_code == 204
    assert (await chatgpt.call()).status_code == 401
