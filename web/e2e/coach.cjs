/**
 * Walks the Coach tab and the page that connects an AI app, as the synthetic lifter, against a running server on localhost.
 *
 *   node web/e2e/coach.cjs [http://localhost:8000] [folder for screenshots]
 *
 * This script plays the AI app: it registers itself, asks for access and waits for the browser on a port of its own.
 * What only a public server shows is checked with an answer from this script in the place of GET /api/ai.
 */
const { createHash, randomBytes } = require("node:crypto");
const http = require("node:http");
const path = require("node:path");
const { chromium } = require("playwright");

const base = process.argv[2] ?? "http://localhost:8000";
const shots = process.argv[3];
const problems = [];
const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); };

async function step(name, run) {
  const start = Date.now();
  await run().catch((e) => { throw new Error(`${name}: ${e.message.split("\n")[0]}`); });
  console.log(`ok  ${name} (${((Date.now() - start) / 1000).toFixed(1)} s)`);
}

async function open(browser, options = {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, permissions: ["clipboard-read", "clipboard-write"], ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(15_000);
  page.on("console", (m) => m.type() === "error" && !m.text().includes("status of 404") && !m.location().url.endsWith("/approve") && problems.push(`console: ${m.text().slice(0, 200)}`));
  page.on("pageerror", (e) => problems.push(`exception: ${e.message}`));
  return page;
}

/** The part of Claude or ChatGPT: https://modelcontextprotocol.io/specification, "Authorization". */
async function aiApp() {
  const landed = [];
  const server = http.createServer((q, a) => { if (q.url.startsWith("/callback")) landed.push(new URL(q.url, "http://localhost")); a.end("<title>The AI app</title>"); });
  await new Promise((ready) => server.listen(0, "127.0.0.1", ready));
  const redirect = `http://127.0.0.1:${server.address().port}/callback`;
  const about = { client_name: "Test app", redirect_uris: [redirect], token_endpoint_auth_method: "none", grant_types: ["authorization_code", "refresh_token"], response_types: ["code"] };
  const answer = await fetch(`${base}/register`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(about) });
  if (!answer.headers.get("content-type")?.includes("json") || !answer.ok) throw new Error(`the app could not register: ${answer.status}`);
  const { client_id } = await answer.json();
  const verifier = randomBytes(32).toString("base64url");
  const ask = {
    response_type: "code", client_id, redirect_uri: redirect, state: "state-of-the-app", scope: "film training", resource: `${base}/mcp`,
    code_challenge: createHash("sha256").update(verifier).digest("base64url"), code_challenge_method: "S256",
  };
  return {
    landed, stop: () => server.close(), url: `${base}/authorize?${new URLSearchParams(ask)}`,
    /** One call of a tool, as the AI makes it. The answer is the data the AI gets. */
    async use(token, name, args = {}) {
      const headers = { "Content-Type": "application/json", Accept: "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18", Authorization: `Bearer ${token}` };
      const sent = await fetch(`${base}/mcp`, { method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }) });
      const text = await sent.text();
      const { result, error } = text ? JSON.parse(text.replace(/^[\s\S]*?data: /, "").trim() || text) : {};
      if (!sent.ok || error || result?.isError) throw new Error(`${name}: ${sent.status} ${(error?.message ?? result?.content?.[0]?.text ?? text).slice(0, 300)}`);
      return result.structuredContent ?? JSON.parse(result.content[0].text);
    },
    async token(code) {
      const body = new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: redirect, client_id, code_verifier: verifier, resource: `${base}/mcp` });
      return (await fetch(`${base}/token`, { method: "POST", body })).json();
    },
  };
}

async function main(browser) {
  const page = await open(browser);
  const get = (url) => page.evaluate((u) => fetch(`/api${u}`).then((r) => r.json()), url);
  const shoot = async (name) => { if (shots) { await page.waitForTimeout(500); await page.screenshot({ path: path.join(shots, `${name}.png`), fullPage: true }); } };
  const app = await aiApp();
  let token, name;      // as the server keeps it: an app it does not know gets its address added
  const toAnotherSite = () => page.locator("main a[href*='claude.ai'], main a[href*='chatgpt.com']").count();

  try {
    await step("say what a server on localhost cannot do", async () => {
      await page.goto(base);
      await page.getByRole("button", { name: /synthetic lifter/i }).click();
      await page.getByRole("link", { name: /ask your own|see how/i }).first().waitFor();
      await page.getByRole("navigation").getByRole("link", { name: "Coach" }).click();
      await page.getByRole("heading", { name: /coached by what the camera saw/i }).waitFor();
      await page.getByText("Claude and ChatGPT cannot reach this server").waitFor();
      expect((await toAnotherSite()) === 0, "no link that cannot work");
      await page.getByRole("button", { name: "Copy the address" }).click();
      await page.getByText("Address copied.").waitFor();
      expect((await page.evaluate(() => navigator.clipboard.readText())) === `${base}/mcp`, "the address on the clipboard");
      await shoot("coach-local");
    });

    await step("offer both apps on a public server", async () => {
      const ai = await get("/ai");
      await page.context().route("https://**", (r) => r.fulfill({ body: "<title>Another site</title>", contentType: "text/html" }));
      await page.route("**/api/ai", (r) => r.fulfill({ json: { ...ai, reachable: true, server_url: "https://sa.example/mcp" } }));
      await page.reload();
      const connect = await page.getByRole("link", { name: /connect claude/i }).getAttribute("href");
      expect(new URL(connect).searchParams.get("connectorUrl") === "https://sa.example/mcp", "the address in the link to Claude");
      await page.getByText("Add custom MCP server").waitFor();
      const [tab] = await Promise.all([page.context().waitForEvent("page"), page.getByRole("link", { name: /^Ask Claude.*argue/i }).click()]);
      await page.getByText("Copied. Paste it if the box is empty.").waitFor();
      const asked = new URL(tab.url()).searchParams.get("q");
      expect(asked?.startsWith("Use Second Attempt"), "the question in the address");
      expect((await tab.evaluate(() => window.opener)) === null, "a tab that cannot reach back");
      await tab.close();
      await page.bringToFront();
      expect((await page.evaluate(() => navigator.clipboard.readText())) === asked, "the same question on the clipboard");
      await shoot("coach-public");
      await page.unroute("**/api/ai");
    });

    await step("refuse an app", async () => {
      await page.goto(app.url);
      await page.getByRole("heading", { name: /^An app called “Test app.*” wants to connect$/ }).waitFor();
      await page.getByText("This comes from a program on this computer").waitFor();
      await page.getByText("Connect only if you just started this yourself in your own app.").waitFor();
      expect((await page.getByRole("navigation").count()) === 0, "a page without tabs");
      expect(!(await page.getByRole("checkbox").isChecked()), "the box for training not ticked");
      await shoot("connect-ai");
      await page.getByRole("button", { name: "Do not connect" }).click();
      await page.waitForURL(/\/callback/);
      expect(app.landed.at(-1).searchParams.get("error") === "access_denied", "a refusal");
      expect((await get2(page, "/ai")).connections.length === 0, "nothing connected");
    });

    await step("ignore a press meant for the page before", async () => {
      await page.goto(app.url);
      const connect = page.getByRole("button", { name: "Connect", exact: true });
      const press = () => connect.evaluate((b) => { const off = b.getAttribute("aria-disabled"); b.click(); return off; });
      expect((await press()) === "true", "Connect to wait at first");
      await page.locator(".agree-end .btn:not([aria-disabled])", { hasText: /^Connect$/ }).waitFor();
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await press();
      await page.waitForTimeout(300);
      expect(new URL(page.url()).pathname === "/connect-ai" && (await get("/ai")).connections.length === 0, "nothing connected by an early press");
    });

    await step("explain a refusal by the server and go on", async () => {
      const refuse = (status, code, message) => page.route("**/approve", (r) => r.fulfill({ status, json: { code, message } }), { times: 1 });
      const connect = page.getByRole("button", { name: "Connect", exact: true });
      await refuse(409, "too_many_ai_apps", "You have connected 10 AI apps.");
      await connect.click();
      await page.getByText("You have connected 10 AI apps.").waitFor();
      await page.getByRole("link", { name: "Open your apps in a new tab" }).waitFor();
      await refuse(403, "training_blocked", "Hevy does not allow that for this app.");
      await page.getByRole("checkbox").check();
      await connect.click();
      await page.getByText("press Connect again").waitFor();
      expect(await page.getByRole("checkbox").isDisabled() && !(await page.getByRole("checkbox").isChecked()), "the box off and not ticked");
      await shoot("connect-ai-refused");
      await connect.click();
      await page.waitForURL(/\/callback/);
      expect((await app.token(app.landed.at(-1).searchParams.get("code"))).scope === "film", "a token for filmed sets only");
    });

    await step("agree to an app and see it in Coach", async () => {
      await page.goto(app.url);
      await page.getByRole("checkbox").check();
      await page.getByRole("button", { name: "Connect", exact: true }).click();
      await page.waitForURL(/\/callback/);
      const { access_token, scope } = await app.token(app.landed.at(-1).searchParams.get("code"));
      token = access_token;
      expect(access_token && scope === "film training", `a token for both scopes, got ${scope}`);
      await page.goto(`${base}/coach`);
      name = (await get("/ai")).connections[0].app_name;
      expect(name.startsWith("Test app"), `the name of the app, got ${name}`);
      await page.getByRole("heading", { name: `“${name}”`, exact: true }).waitFor();
      await page.getByText("Sees your filmed sets and your training from Hevy.").waitFor();
      await shoot("coach-connected");
    });

    await step("read a note, a test and a routine edit that the app left", async () => {
      const { newest_filmed_sets: [set] } = await app.use(token, "overview");
      const { reps } = await app.use(token, "get_filmed_set", { set_id: set.set_id });
      const { ref } = reps.at(-1).readings.find((r) => r.ref.endsWith("/sticking_height"));
      const note = { title: "Check the rep before the miss", body: "It stopped at {1} of the way up.\n\nSecond line.", evidence: [ref] };
      const refused = await app.use(token, "leave_note", { ...note, body: "<b>First</b> line of the note." }).catch((e) => e.message);
      expect(/markup/.test(refused), "a note with markup refused");
      const typed = await app.use(token, "leave_note", { ...note, body: "It stopped at 39% of the way up." }).catch((e) => e.message);
      expect(/Nothing was saved/.test(typed), "a note with a typed figure refused");
      await app.use(token, "leave_note", note);
      await app.use(token, "suggest_test", { set_id: set.set_id, why: "The bar slows down in the same place every time." });
      const { routines: [routine] } = await app.use(token, "list_routines");
      const { exercises: [exercise] } = await app.use(token, "get_routine", { routine_id: routine.routine_id });
      await app.use(token, "suggest_routine_change", {
        routine_id: routine.routine_id, reason: "A cue to try in the next session.",
        edits: [{ kind: "set_note", exercise_index: 0, template_id: exercise.template_id, note: "Stay tight at the bottom.", why: "The cue is new." }],
      });
      await page.goto(base);
      await page.getByText(/suggest.*wait|decision/i).first().waitFor();
      await shoot("today-waiting");
      await page.goto(`${base}/coach`);
      await page.getByRole("heading", { name: "Waiting for your decision" }).waitFor();
      expect((await page.getByText(`Suggested by the connected app “${name}”`).count()) === 2, "both suggestions with the name of the app");
      const text = await page.locator(".note blockquote p").evaluate((p) => {
        const seen = p.cloneNode(true);
        seen.querySelectorAll(".visually-hidden").forEach((x) => x.remove());
        return seen.textContent;
      });
      expect(/^It stopped at \d+%1 of the way up\.\n\nSecond line\.$/.test(text), `the measured value in the note, got ${text}`);
      await page.getByText(`Words by the connected app “${name}”, not checked by us. Figures from your films. We never ask for a password, and it does not need one.`).waitFor();
      await page.locator(".fig").click();
      await page.locator(".note .lit:focus", { hasText: "Height of the slowest point" }).waitFor();
      await shoot("coach-full");
      await page.getByRole("link", { name: "Open the filmed set" }).first().click();
      await page.getByRole("heading", { name: "What your AI wrote" }).waitFor();
      await page.locator(".fig").click();
      await page.waitForFunction(() => {                                  // the rep is chosen, and its video is on screen
        const at = document.querySelector(".rep:not(.rep-all)[aria-pressed='true']")?.getBoundingClientRect();
        return at && at.top > 0 && at.bottom < innerHeight;
      });
      await shoot("set-note");
      await page.goto(`${base}/tests`);
      await page.getByText(`Suggested by the connected app “${name}”`).first().waitFor();
      await shoot("tests-suggested");
      const before = (await get("/experiments")).length;
      await page.goto(base);
      await page.getByRole("button", { name: "Look at the test" }).click();
      await page.getByText(`Suggested by the connected app “${name}”. Its reason, not checked by us:`).waitFor();
      expect((await get("/experiments")).length === before, "Today to open the test that waits, not to add a copy");
      expect(!(await page.locator(".protocol").innerText()).includes("same place every time"), "the reason of the app apart from our plan");
      await shoot("test-suggested");
      const own = await app.use(token, "suggest_test", {
        set_id: set.set_id, why: "Slow lowering keeps the bar over the foot.", change: { label: "Tempo squats", instruction: "2 sets of 5 squats, lowered slowly, after the main sets" },
      });
      await page.goto(`${base}/tests/${own.test_id}`);
      await page.getByText("“Slow lowering keeps the bar over the foot.”").waitFor();
      await page.getByRole("heading", { level: 1, name: /: “Tempo squats”\?$/ }).waitFor();
      const plan = await page.locator(".protocol").innerText();
      expect(plan.includes("suggests this change.") && !plan.includes("over the foot"), "the reason of the app apart from our plan, in a test of its own change");
      await page.getByText(`The change is in the words of the connected app “${name}”, not checked by us.`).waitFor();
      await shoot("test-own-change");
    });

    await step("decide on all four", async () => {
      await page.goto(`${base}/coach`);
      await page.getByRole("button", { name: "Dismiss" }).first().waitFor();
      while (await page.locator(".coach-decide").count()) {
        const left = await page.locator(".coach-decide > *").count();
        await page.locator(".coach-decide").getByRole("button", { name: /^(Dismiss|Keep as is)$/ }).first().click();
        await page.waitForFunction((n) => document.querySelectorAll(".coach-decide > *").length < n, left);
      }
      expect((await get("/experiments")).every((e) => !e.suggested_by || e.status === "abandoned"), "the test dismissed");
      expect((await get("/proposals")).every((p) => !p.suggested_by || p.status === "rejected"), "the edit turned down");
      await page.getByRole("button", { name: /^Delete the note/ }).click();
      await page.getByRole("button", { name: "Yes, delete it" }).click();
      await page.getByText("Note deleted.").waitFor();
      expect((await get("/ai")).notes.length === 0, "no note left");
    });

    await step("say that a used link is over", async () => {
      await page.goto(`${base}/connect-ai?request=no-such-request`);
      await page.getByRole("heading", { name: "This request is no longer open" }).waitFor();
    });

    await step("explain what went wrong before the question, also signed out", async () => {
      const guest = await open(browser);
      for (const [code, title] of [["unknown_app", "Add Second Attempt to your AI app again"], ["too_many", "Too many attempts to connect"], ["bad_request", "Your AI app could not connect"], ["something-new", "Your AI app could not connect"]]) {
        await guest.goto(`${base}/connect-ai?problem=${code}`);
        await guest.getByRole("heading", { name: title }).waitFor();
        expect((await guest.getByRole("button").count()) === 0, "nothing to agree to");
        expect(!/shared/i.test(await guest.locator("main").innerText()), "no word on what was shared, which this page cannot know");
      }
      await guest.getByRole("link", { name: "Open Coach in Second Attempt" }).click();
      await guest.getByRole("button", { name: /synthetic lifter/i }).waitFor();
      await guest.context().close();
    });

    await step("disconnect after a second question", async () => {
      await page.goto(`${base}/coach`);
      await page.getByRole("button", { name: `Disconnect “${name}”` }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Disconnect", exact: true }).click();
      await page.getByText(`The connected app “${name}” is disconnected.`).waitFor();
      expect((await get("/ai")).connections.length === 0, "nothing connected");
      await page.getByRole("heading", { name: /coached by what the camera saw/i }).waitFor();
    });

    await step("sign in on the way", async () => {
      const guest = await open(browser);
      await guest.goto(app.url);
      await guest.getByRole("heading", { name: /An AI app wants to connect/ }).waitFor();
      await guest.goto(`${guest.url()}&auth_error=access_denied`);        // how the server answers a failed sign-in with Hevy
      await guest.getByText("Hevy was not connected").waitFor();
      await guest.getByRole("button", { name: /synthetic lifter/i }).click();
      await guest.getByRole("heading", { name: /^An app called “Test app.*” wants to connect$/ }).waitFor();
      await guest.getByText("This data is synthetic").waitFor();
      expect((await guest.getByText("Hevy was not connected").count()) === 0, "the old failure gone after the choice");
      expect(new URL(guest.url()).pathname === "/connect-ai", "to stay on the page");
      await leave(guest);
      await guest.context().close();
    });
  } finally {
    app.stop();
    await leave(page).catch(() => undefined);
  }
}

/** From a page of another site, such as the one the app landed on. */
async function get2(page, url) {
  return (await page.context().request.get(`${base}/api${url}`)).json();
}

async function leave(page) {
  const { csrf_token } = await get2(page, "/session");
  await page.context().request.post(`${base}/api/auth/disconnect`, { headers: { "X-CSRF-Token": csrf_token } });
}

(async () => {
  const browser = await chromium.launch();
  try {
    await main(browser);
  } catch (error) {
    problems.push(error.message.split("\n")[0]);
  } finally {
    await browser.close();
  }
  for (const p of new Set(problems)) console.error(`FAIL ${p}`);
  process.exitCode = problems.length ? 1 : 0;
})();
