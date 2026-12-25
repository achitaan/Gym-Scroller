/**
 * Accessibility check of every screen in a real browser against a running server, as the synthetic lifter.
 *
 *   node web/e2e/a11y.cjs [http://localhost:8000] [folder for screenshots]
 *
 * Runs axe-core (WCAG 2.2 A and AA plus best practices) on every route and on its open dialogs, open details and error
 * states, in both themes at phone and desktop size. Then checks what axe cannot see: nothing wider than a 320 px
 * screen, keyboard focus after navigation, and focus kept in and returned by dialogs.
 *
 * axe-core is not a dependency of the app: npm install --no-save axe-core, or point AXE_PATH at axe.min.js.
 */
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const base = process.argv[2] ?? "http://localhost:8000";
const shots = process.argv[3];
const only = process.env.A11Y_ONLY?.split(",");

function axeSource() {
  try {
    return fs.readFileSync(process.env.AXE_PATH ?? require.resolve("axe-core/axe.min.js"), "utf8");
  } catch {
    console.error("axe-core is not installed. In web/ run: npm install --no-save axe-core\nor set AXE_PATH to a copy of axe.min.js.");
    process.exit(2);
  }
}
const axe = axeSource();
const problems = [];
const report = (where, what) => problems.push(`${where}: ${what}`);

const openDetails = (page) => page.evaluate(() => document.querySelectorAll("details").forEach((d) => { d.open = true; }));
const dialog = (page) => page.locator("dialog[open]").waitFor();
const failing = (pattern) => async (page) => page.route(pattern, (r) => r.fulfill({ status: 500, json: { code: "internal", message: "Something went wrong on the server. Try again in a moment." } }));
const button = (page, name) => page.getByRole("button", { name }).first();

/** name, path, what to wait for, then optionally: before the visit, and what to do on the page. */
const SCREENS = [
  { name: "today", path: "/", ready: ".lifts" },
  { name: "today-details", path: "/", ready: ".log li", act: openDetails },
  { name: "today-error", path: "/", ready: ".notice-error", before: failing(/\/api\/(coach|progress|workouts)/) },
  { name: "today-empty", path: "/", ready: "text=Your Hevy log is empty", before: (p) => patchSession(p, { workout_count: 0, last_sync_at: new Date().toISOString() }) },
  { name: "today-other", path: "/", ready: ".logged svg", before: noBarbell },
  { name: "lift", path: "/lift/squat", ready: ".lift-cols .table" },
  { name: "lift-empty", path: "/lift/bench", ready: ".notice", before: (p) => p.route("**/api/progress", async (r) => {
    const all = await (await r.fetch()).json();
    return r.fulfill({ json: all.map((l) => ({ ...l, points: [], fitted: [] })) });
  }) },
  { name: "film", path: "/film", ready: "h1" },
  { name: "analysis", path: "/film/demo-analysis", ready: "h1" },
  { name: "example", path: "/film/example", ready: ".stage-key", act: openDetails },
  { name: "analysis-details", path: "/film/demo-analysis", ready: "h1", act: openDetails },
  { name: "analysis-sound", path: "/film/demo-analysis", ready: ".hear", act: async (p) => { await button(p, "Hear the bar").click(); await p.getByText("Sound is on.").waitFor(); await button(p, "Hear both").click(); await p.locator(".hear-both [data-on]").waitFor(); } },
  { name: "analysis-missing", path: "/film/no-such-set", ready: ".notice, h1" },
  { name: "tests", path: "/tests", ready: ".tests" },
  { name: "tests-error", path: "/tests", ready: ".notice-error", before: failing("**/api/experiments") },
  { name: "test-finished", path: "/tests/demo-experiment-bench", ready: ".plot", act: openDetails },
  { name: "test-new", path: () => `/tests/${draft}`, ready: ".protocol" },
  { name: "test-routines", path: () => `/tests/${draft}`, ready: ".protocol", act: async (p) => { await button(p, "Put it in my routine").click(); await p.locator(".pick").waitFor(); } },
  { name: "test-diff", path: () => `/tests/${draft}`, ready: ".protocol", act: async (p) => {
    await button(p, "Put it in my routine").click();
    await p.locator(".pick input").first().check();
    await button(p, "Show me the change").click();
    await p.locator(".diff").waitFor();
    await openDetails(p);
  } },
  { name: "test-cautions", path: () => `/tests/${draft}`, ready: ".protocol .notice", before: withServerWords },
  { name: "test-placed", path: () => `/tests/${draft}`, ready: ".placed", before: withServerWords, act: async (p) => {
    await button(p, "Put it in another routine").click();
    await p.locator(".pick input:disabled").waitFor();
  } },
  { name: "calls", path: "/calls?lift=deadlift", ready: ".call-reveal", act: openDetails },
  { name: "calls-empty", path: "/calls", ready: ".call-new", before: (p) => p.route("**/api/calls", async (r) => r.fulfill({ json: { ...(await (await r.fetch()).json()), calls: [], duels: [], recent_sets: [] } })) },
  { name: "calls-error", path: "/calls", ready: ".notice-error", before: failing("**/api/calls") },
  { name: "platform", path: "/platform", ready: ".lift-row", act: openDetails },
  { name: "platform-edit", path: "/platform", ready: ".lift-row", act: async (p) => { await button(p, /^change squat/i).click(); await dialog(p); } },
  { name: "platform-live", path: "/platform", ready: ".lift-row", act: async (p) => {
    await p.locator("input[value=live]").check();
    await p.locator(".platform[aria-busy=false]").waitFor();
    await button(p, "I missed my opener").click();
    await p.locator(".now").waitFor();
  } },
  { name: "coach-local", path: "/coach", ready: ".connect-off" },
  { name: "coach-public", path: "/coach", ready: ".connect", before: (p) => withAi(p, { connections: [], notes: [] }) },
  { name: "coach-unfilmed", path: "/coach", ready: ".questions", before: (p) => p.route("**/api/ai", async (r) => r.fulfill({ json: { ...(await (await r.fetch()).json()), filmed_sets: 0 } })) },
  { name: "coach-connected", path: "/coach", ready: ".note", before: withAi, act: async (p) => { await p.locator(".suggested").waitFor(); await openDetails(p); await p.locator(".fig").click(); await p.locator(".lit").waitFor(); } },
  { name: "coach-disconnect", path: "/coach", ready: ".note", before: withAi, act: async (p) => { await button(p, /^Disconnect/).click(); await dialog(p); } },
  { name: "today-suggestion", path: "/", ready: ".your-ai a[href='/coach'] svg", before: withAi },
  { name: "analysis-note", path: "/film/demo-analysis", ready: ".note", before: withAi },
  { name: "connect-ai", path: "/connect-ai?request=x", ready: ".agree-end", before: (p) => p.route("**/api/ai/requests/x", (r) => r.fulfill({ json: {
    id: "x", app_name: "An app with a rather long name of its own", kind: "other", returns_to: "connector.a-rather-long-hostname.example.com", on_this_computer: false,
    asks_training: true, training_blocked: "Hevy has not approved sharing its data with this app.", expires_at: new Date().toISOString() } })) },
  { name: "connect-ai-problem", path: "/connect-ai?problem=unknown_app", ready: "h1", signedOut: true },
  { name: "connect-ai-signed-out", path: "/connect-ai?request=x", ready: ".welcome-actions", signedOut: true },
  { name: "account", path: "/account", ready: ".settings" },
  { name: "account-real", path: "/account", ready: ".settings", before: asRealAccount, act: async (p) => { await button(p, "Disconnect and delete").click(); await dialog(p); } },
  { name: "sync", path: "/sync", ready: "text=See what to do today" },
  { name: "privacy", path: "/privacy", ready: ".prose" },
  { name: "terms", path: "/terms", ready: ".prose" },
  { name: "not-found", path: "/nothing-here", ready: "h1" },
  { name: "welcome", path: "/", ready: ".welcome", signedOut: true },
  { name: "welcome-error", path: "/?auth_error=access_denied", ready: ".notice", signedOut: true },
  { name: "welcome-connect", path: "/", ready: ".welcome", signedOut: true, before: (p) => patchSession(p, { hevy_configured: true }), act: async (p) => { await button(p, "Connect Hevy").click(); await dialog(p); } },
];
let draft;

/** A log without a barbell squat, bench press or deadlift: one lift by weight, one by reps, one logged once. */
async function noBarbell(page) {
  const set = (weight_kg, reps) => ({ index: 0, type: "normal", weight_kg, reps });
  await page.route("**/api/workouts?*", (r) => r.fulfill({ json: Array.from({ length: 9 }, (_, i) => ({
    id: `w${i}`, title: "Upper", start_time: new Date(Date.now() - (i * 4 + 1) * 86_400_000).toISOString(), exercises: [
      { index: 0, template_id: "a", title: "Overhead Press (Dumbbell)", sets: [set(30 - i, 10)] },
      { index: 1, template_id: "b", title: "Pull Up", sets: [set(null, 10 - (i % 4))] },
      ...(i ? [] : [{ index: 2, template_id: "c", title: "Seated Leg Press With A Rather Long Custom Name", sets: [set(102.5, 12)] }]),
    ],
  })) }));
  await page.route("**/api/progress", async (r) => {
    const all = await (await r.fetch()).json();
    return r.fulfill({ json: all.map((l) => ({ ...l, points: [], fitted: [] })) });
  });
}

/** What our server adds to a test once an AI app chose a load, and once the change went into a routine. */
function withServerWords(page) {
  return page.route("**/api/experiments", async (r) => {
    const all = await (await r.fetch()).json();
    return r.fulfill({ json: all.map((e) => ({ ...e, applied_to: [{ routine_id: "demo-routine-squat", routine_title: "Squat day", exercises: {} }],
      cautions: ["Nothing in your log of the last 26 weeks says whether 125 kg fits. It is above your estimated squat max of 120 kg."] })) });
  });
}

function patchSession(page, patch) {
  return page.route("**/api/session", async (r) => r.fulfill({ json: { ...(await (await r.fetch()).json()), ...patch } }));
}
/** What a public server answers once an AI app is connected, has written a note and has suggested the draft test. */
async function withAi(page, patch = {}) {
  const now = new Date().toISOString();
  const evidence = [{ text: "Rep 4 stopped and came back down.", source: "video", ref: "rep:4", value: { value: 39.4, unit: "%", sigma: 2, basis: "measured" } }];
  const ai = {
    server_url: "https://a-rather-long-hostname.example.com/mcp", reachable: true, training_kinds: ["claude"], filmed_sets: 1,
    connections: [{ id: "c", app_name: "Claude", kind: "claude", returns_to: "claude.ai", shares_training: true, created_at: now, last_used_at: now }],
    notes: [{ id: "n", created_at: now, author: "An app with a rather long name of its own (connector.a-rather-long-hostname.example.com)", author_kind: "other", title: "The grind starts before the miss", body: "It stopped at {1}.\n\nHow deep: {2}.", evidence, lift: "squat", analysis_id: "demo-analysis" }],
    ...patch,
  };
  await page.route("**/api/ai", (r) => r.fulfill({ json: ai }));
  await page.route("**/api/experiments", async (r) => {
    const all = await (await r.fetch()).json();
    return r.fulfill({ json: all.map((e) => (e.status === "proposed" ? { ...e, suggested_by: "Claude", suggested_reason: "The bar slows in the same place every time." } : e)) });
  });
}
function asRealAccount(page) {
  return patchSession(page, { is_demo: false, username: "a_username_as_long_as_hevy_will_ever_allow" });
}

async function visit(context, screen) {
  const page = await context.newPage();
  page.setDefaultTimeout(15_000);
  await screen.before?.(page);
  await page.goto(base + (typeof screen.path === "function" ? screen.path() : screen.path));
  await page.locator(screen.ready).first().waitFor();
  await screen.act?.(page);
  await page.waitForTimeout(250);
  return page;
}

async function audit(page, where) {
  await page.evaluate(axe);
  const violations = await page.evaluate(async () => {
    const found = await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] });
    return found.violations.map((v) => ({ id: v.id, help: v.help, nodes: v.nodes.map((n) => `${n.target.join(" ")} ${n.any[0]?.message ?? ""}`) }));
  });
  for (const v of violations) report(where, `${v.id} (${v.help})\n      ${v.nodes.slice(0, 4).join("\n      ")}${v.nodes.length > 4 ? `\n      and ${v.nodes.length - 4} more` : ""}`);
  const wide = await page.evaluate(() => {
    const limit = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth <= limit) return null;
    const out = [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > limit + 1);
    return `${document.documentElement.scrollWidth - limit} px wider than the screen, from ${out.slice(0, 3).map((e) => `${e.tagName.toLowerCase()}.${e.getAttribute("class") ?? ""}`).join(", ")}`;
  });
  if (wide) report(where, wide);
}

async function sweep(browser, signedIn, look) {
  const { name, viewport, colorScheme } = look;
  for (const screen of SCREENS) {
    if (only && !only.includes(screen.name)) continue;
    const context = await browser.newContext({
      viewport, colorScheme, reducedMotion: "reduce", storageState: screen.signedOut ? undefined : signedIn,
    });
    const where = `${screen.name} (${name})`;
    try {
      const page = await visit(context, screen);
      if (look.rootFont) {
        await page.addStyleTag({ content: `html{font-size:${look.rootFont}}` }).catch(() => undefined);
        await page.waitForTimeout(200);
      }
      await audit(page, where);
      if (shots) await page.screenshot({ path: path.join(shots, `${screen.name}-${name}.png`), fullPage: true });
    } catch (error) {
      report(where, error.message.split("\n")[0]);
    }
    await context.close();
  }
}

/** Focus lands on the new page after navigation; dialogs keep it and give it back. No pointer is used. */
async function keyboard(browser, signedIn) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, storageState: signedIn });
  const page = await context.newPage();
  page.setDefaultTimeout(15_000);
  const focused = () => page.evaluate(() => {
    const e = document.activeElement;
    return { tag: e.tagName, text: (e.getAttribute("aria-label") ?? e.textContent ?? "").trim().slice(0, 60), inDialog: !!e.closest("dialog[open]"), body: e === document.body };
  });
  const tabTo = async (text, limit = 80) => {
    for (let i = 0; i < limit; i++) {
      await page.keyboard.press("Tab");
      const f = await focused();
      if (text.test(f.text)) return true;
    }
    report("keyboard", `could not reach ${text} with Tab`);
    return false;
  };
  const expectHeading = async (what) => {
    await page.waitForTimeout(400);
    const f = await focused();
    if (f.tag !== "H1") report("keyboard", `after opening ${what}, focus is on ${f.tag} "${f.text}" and not on the page heading`);
  };

  await page.goto(base);
  await page.locator(".lifts").waitFor();
  for (const [link, what, ready] of [[/^Tests$/, "Tests", ".tests"], [/^Coach$/, "Coach", ".connect-off"], [/^Platform$/, "Platform", ".lift-row"], [/^Film$/, "Film", "h1"], [/^Today$/, "Today", ".lifts"]]) {
    await page.evaluate(() => document.activeElement?.blur());
    if (!(await tabTo(link))) continue;
    await page.keyboard.press("Enter");
    await page.locator(ready).first().waitFor();
    await expectHeading(what);
  }

  await page.goto(`${base}/platform`);
  await page.locator(".platform[aria-busy=false]").waitFor();
  if (await tabTo(/^change squat/i)) {
    await page.keyboard.press("Enter");
    await page.locator("dialog[open]").waitFor();
    for (let i = 0; i < 9; i++) {
      const f = await focused();
      if (!f.inDialog && !f.body) report("keyboard", `focus left the open dialog for ${f.tag} "${f.text}"`);
      await page.keyboard.press("Tab");
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    const back = await focused();
    if (!/^change squat/i.test(back.text)) report("keyboard", `closing the dialog left focus on ${back.tag} "${back.text}"`);
  }
  await context.close();
}

async function main(browser) {
  const entry = await browser.newContext();
  const page = await entry.newPage();
  await page.goto(base);
  await page.getByRole("button", { name: /synthetic lifter/i }).click();
  await page.locator(".lifts").waitFor();
  draft = await page.evaluate(async () => {
    const { csrf_token } = await (await fetch("/api/session")).json();
    // One call waits for the lifter's number, and one shows the numbers of all callers.
    const post = (url, body) => fetch(`/api/calls${url}`, { method: "POST", headers: { "X-CSRF-Token": csrf_token, "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
    await post("", { lift: "squat", weight_kg: 172.5, reps: 1 });
    const { id } = await post("", { lift: "deadlift", weight_kg: 210, reps: 1 });
    await post(`/${id}/number`, { p_make: 0.7 });
    const made = await fetch("/api/analyses/demo-analysis/experiment", { method: "POST", headers: { "X-CSRF-Token": csrf_token } });
    const saved = await fetch("/api/experiments", { method: "POST", headers: { "X-CSRF-Token": csrf_token, "Content-Type": "application/json" }, body: JSON.stringify(await made.json()) });
    return (await saved.json()).id;
  });
  const signedIn = await entry.storageState();

  const phone = { width: 390, height: 844 };
  const desktop = { width: 1280, height: 800 };
  const looks = [
    { name: "phone-light", viewport: phone, colorScheme: "light" },
    { name: "phone-dark", viewport: phone, colorScheme: "dark" },
    { name: "desktop-light", viewport: desktop, colorScheme: "light" },
    { name: "desktop-dark", viewport: desktop, colorScheme: "dark" },
    { name: "narrow", viewport: { width: 320, height: 640 }, colorScheme: "light" },
    { name: "landscape", viewport: { width: 740, height: 360 }, colorScheme: "light" },
    { name: "large-text", viewport: phone, colorScheme: "light", rootFont: "200%" },
  ].filter((l) => !process.env.A11Y_LOOK || process.env.A11Y_LOOK.split(",").includes(l.name));
  for (const look of looks) {
    const before = problems.length;
    await sweep(browser, signedIn, look);
    console.log(`${problems.length === before ? "ok  " : "FAIL"} ${look.name}`);
  }
  const before = problems.length;
  await keyboard(browser, signedIn);
  console.log(`${problems.length === before ? "ok  " : "FAIL"} keyboard`);
  await page.evaluate(async () => {
    const { csrf_token } = await (await fetch("/api/session")).json();
    await fetch("/api/auth/disconnect", { method: "POST", headers: { "X-CSRF-Token": csrf_token } });
  });
}

(async () => {
  const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
  try {
    await main(browser);
  } catch (error) {
    report("setup", error.message.split("\n")[0]);
  } finally {
    await browser.close();
  }
  for (const p of problems) console.error(`FAIL ${p}`);
  process.exitCode = problems.length ? 1 : 0;
})();
