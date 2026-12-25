/**
 * Connects the real app to the fake Hevy in api/tests/fake_hevy and walks an account from sign-in to deletion.
 *
 *   node web/e2e/hevy.cjs <built web folder> [app port, 8961] [fake Hevy port, 8971]
 *
 * Starts and stops both servers itself, on a database it throws away. No request reaches the real Hevy.
 */
const { execFileSync, spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { isDeepStrictEqual } = require("node:util");
const { chromium } = require("playwright");

const dist = path.resolve(process.argv[2] ?? "web/dist");
const [appPort, hevyPort] = [process.argv[3] ?? "8961", process.argv[4] ?? "8971"];
const app = `http://localhost:${appPort}`;
const hevy = `http://127.0.0.1:${hevyPort}`; // another site than the app, as in production
const api = path.join(__dirname, "../../api");
const python = process.env.PYTHON ?? path.join(__dirname, "../../.venv/bin/python");
const folder = fs.mkdtempSync(path.join(os.tmpdir(), "sa-hevy-"));
const database = path.join(folder, "test.db");
const problems = [];
const pages = [];
let log = "";

// After a 429 the app waits a minute before it asks Hevy again. Two seconds are enough to test the behaviour.
const LAUNCH = `import second_attempt.hevy.client as c, uvicorn; c.COOLDOWN_S = 2; uvicorn.run("second_attempt.main:app", port=${appPort})`;

function serve(args, env = {}) {
  // Several BLAS threads on a busy machine turn a 0.1 s trend fit into minutes.
  const child = spawn(python, args, { cwd: api, env: { ...process.env, OPENBLAS_NUM_THREADS: "1", ...env } });
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (d) => { log += d; });
  child.on("exit", (code) => code && problems.push(`a server stopped by itself: ${log.slice(-300)}`)); // such as a port in use
  return child;
}

async function up(url) {
  for (let i = 0; i < 100; i++) {
    if (await fetch(url).then(() => true, () => false)) return;
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`${url} did not start: ${log.slice(-600)}`);
}

const act = (action, body = {}) => fetch(`${hevy}/test/${action}`, { method: "POST", body: JSON.stringify(body) }).then((r) => r.json());
const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); };
const same = (a, b, what) => expect(isDeepStrictEqual(a, b), `${what}: ${JSON.stringify(b)}, got ${JSON.stringify(a)}`);

async function step(name, run) {
  const start = Date.now();
  await run().catch(async (e) => {
    for (const p of pages) console.error(`--- ${p.url()}\n${(await p.locator("main").innerText().catch(() => "")).slice(0, 700)}`);
    throw new Error(`${name}: ${e.message.split("\n")[0]}`);
  });
  console.log(`ok  ${name} (${((Date.now() - start) / 1000).toFixed(1)} s)`);
}

async function visitor(browser) {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
  pages.push(page);
  page.setDefaultTimeout(10_000);
  page.on("pageerror", (e) => problems.push(`exception: ${e.message}`));
  page.on("request", (r) => { if (/^https?:/.test(r.url()) && ![app, hevy].includes(new URL(r.url()).origin)) problems.push(`left the test: ${r.url()}`); });
  page.on("response", (r) => { if (r.status() >= 500) problems.push(`${r.status()} ${r.url()}`); });
  return {
    page,
    get: (url) => page.evaluate((u) => fetch(`/api${u}`).then((r) => r.json()), url),
    post: (url) => page.evaluate(async (u) => {
      const { csrf_token } = await fetch("/api/session").then((r) => r.json());
      return fetch(`/api${u}`, { method: "POST", headers: { "X-CSRF-Token": csrf_token } }).then((r) => r.status);
    }, url),
    async connect(link, bodyWeight) {
      await page.goto(app);
      await page.getByRole("button", { name: "Connect Hevy" }).click();
      if (bodyWeight) await page.getByRole("checkbox").check();
      await page.getByRole("button", { name: "Continue to hevy.com" }).click();
      await page.getByRole("link", { name: link }).click();
    },
  };
}

async function main(browser) {
  const jane = await visitor(browser);
  const { page } = jane;

  await step("decline on hevy.com", async () => {
    await jane.connect("Decline");
    await page.getByText("You declined access on hevy.com").waitFor();
  });

  await step("connect, and hit the rate limit in the middle of 600 workouts", async () => {
    await act("limit", { remaining: 40 });
    await jane.connect("Allow as pounds", true);
    await page.getByText(/Hevy is limiting requests/).waitFor();
    const { workout_count: read } = await jane.get("/session");
    expect(read > 0 && read < 600, `part of the log, got ${read}`);
  });

  await step("sync again and get the rest", async () => {
    await act("limit", { remaining: null });
    await page.waitForTimeout(2200);
    await page.goto(`${app}/sync`);
    await page.getByRole("heading", { name: "workouts read from Hevy" }).waitFor();
    same(await page.locator(".score").innerText(), "600", "the count on the screen");
    expect(await page.getByText("still missing").count() === 0, "no warning about missing history");
    await page.getByRole("button", { name: "See what to do today" }).click();
  });

  await step("Today shows this lifter's numbers in pounds", async () => {
    await page.getByRole("heading", { name: "Your three lifts" }).waitFor();
    await page.locator(".lift-num").first().waitFor();
    const shown = await page.locator(".lift-num .num").allInnerTexts();
    // The last twelve sessions of each lift are all-out singles at these loads, so the estimate has to land there.
    [405, 275, 495].forEach((lb, i) => expect(shown[i].endsWith("lb") && Math.abs(parseFloat(shown[i]) - lb) <= 5, `about ${lb} lb, got ${shown[i]}`));
    expect((await jane.get("/coach")).recommendations.length > 0, "a recommendation");
    same((await jane.get("/me/export")).body_weights.map((b) => b.weight_kg), [90.718474], "body weight, read with consent");
  });

  await step("approve a routine edit and find it in Hevy", async () => {
    const [before] = (await act("state")).routines.pounds;
    await page.getByRole("button", { name: "Look at the test" }).first().click();
    await page.getByRole("button", { name: "Put it in my routine" }).click();
    await page.getByRole("radio", { name: /Squat day/ }).check();
    await page.getByRole("button", { name: "Show me the change" }).click();
    await page.getByRole("button", { name: "Apply to Hevy" }).waitFor();
    same((await act("state")).puts, [], "nothing written before Apply");
    await page.getByRole("button", { name: "Apply to Hevy" }).click();
    await page.getByText("Written to your Hevy routine.").waitFor();
    const { puts, routines } = await act("state");
    same(puts.length, 1, "one write");
    const [after] = routines.pounds;
    same(after.exercises.length, before.exercises.length + 1, "one more exercise");
    const plain = (e) => ({ ...e, pinned_notes: e.pinned_notes.map((n) => n.content) }); // Hevy renews note ids on every write
    same(after.exercises.slice(0, -1).map(plain), before.exercises.map(plain), "the other exercises");
    same([after.title, after.folder_id], [before.title, before.folder_id], "title and folder");
    same((await jane.get("/routines"))[0].exercises.length, after.exercises.length, "the same routine in the app");
  });

  await step("the token expires while two requests are under way", async () => {
    const refreshes = async () => (await act("state")).requests.filter(([, url]) => url === "/api/token").length;
    const earlier = await refreshes();
    await act("expire");
    same(await Promise.all([jane.post("/sync"), jane.page.evaluate(() => fetch("/api/exercise-history/D04AC939").then((r) => r.status))]), [200, 200], "both answers");
    same(await refreshes(), earlier + 1, "one refresh");
  });

  await step("a workout saved in Hevy arrives by webhook", async () => {
    same(await act("log", { user: "pounds", id: "forged", signing: { secret: "wrong" } }), { status: 401 }, "a forged signature");
    same(await act("log", { user: "pounds", id: "just-now" }), { status: 200 }, "a signed one");
    await page.waitForTimeout(500);
    same((await jane.get("/workouts?limit=1"))[0].id, "just-now", "the newest workout");
  });

  const max = await visitor(browser);
  await step("a second lifter sees only their own log, in kilograms", async () => {
    await max.connect("Allow as kilos", false);
    await max.page.getByRole("heading", { name: "workouts read from Hevy" }).waitFor();
    const mine = await max.get("/me/export");
    same([mine.workouts.length, mine.account.units, mine.body_weights, mine.proposals, mine.experiments], [12, "metric", [], [], []], "their data");
    expect(mine.workouts.every((w) => w.id.startsWith("k-")), "only their workouts");
    const [proposal] = await jane.get("/proposals");
    same(await max.post(`/proposals/${proposal.id}/apply`), 404, "no access to another lifter's edit");
  });

  await step("somebody who filmed nothing can open an example that is not theirs", async () => {
    await max.page.goto(`${app}/film`);
    await max.page.getByRole("link", { name: /See an example set/ }).click();
    await max.page.getByText("Example, synthetic lifter").waitFor();
    await max.page.getByRole("heading", { name: "Rep 4 failed at about 40% of the way up." }).waitFor();
    for (const name of ["Test a fix", "Share", "Delete"]) same(await max.page.getByRole("button", { name }).count(), 0, `buttons called ${name}`);
    same(await max.get("/analyses"), [], "their filmed sets");
    await max.page.goto(`${app}/coach`);
    await max.page.getByRole("heading", { name: "Question the example set" }).waitFor();
  });

  await step("access removed inside Hevy ends the session here", async () => {
    await act("revoke", { user: "kilos" });
    await max.page.goto(`${app}/account`);
    await max.page.getByRole("button", { name: "Sync with Hevy" }).click();
    await max.page.getByText("Your session ended").waitFor();
    expect((await jane.get("/session")).workout_count > 600, "the first lifter is not affected");
  });

  await step("disconnect deletes everything", async () => {
    const count = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print({t: n for (t,) in c.execute(\"select name from sqlite_master where type='table'\").fetchall() if (n := c.execute(f'select count(*) from {t}').fetchone()[0])})";
    const rows = () => execFileSync(python, ["-c", count, database]).toString().trim();
    expect(/'workouts': 601\b/.test(rows()), `this database to hold the log, got ${rows()}`);
    await page.goto(`${app}/account`);
    await page.getByRole("button", { name: "Disconnect and delete" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Disconnect and delete" }).click();
    await page.getByRole("button", { name: "Connect Hevy" }).waitFor();
    same(rows(), "{}", "tables that still hold rows");
  });

  await step("every request followed the documentation, and no key reached a log", async () => {
    const { drift, requests } = await act("state");
    same(drift, [], "differences from openapi.json");
    same([...new Set(requests.filter(([method]) => method !== "GET").map(([method, url]) => `${method} ${url}`))], ["POST /api/token", "PUT /v1/routines/pounds-routine"], "the only writes");
    expect(!/access-\d|refresh-\d|client-secret|code=/.test(log), "no token, secret or code in the server log");
  });
}

(async () => {
  const servers = [
    serve(["-m", "tests.fake_hevy", "--port", hevyPort, "--app", app]),
    serve(["-c", LAUNCH], {
      SA_WEB_DIST: dist, SA_DATABASE_URL: `sqlite+aiosqlite:///${database}`, SA_PUBLIC_URL: app,
      SA_HEVY_CLIENT_ID: "client-id", SA_HEVY_CLIENT_SECRET: "client-secret",
      SA_HEVY_AUTHORIZE_URL: `${hevy}/oauth/authorize`, SA_HEVY_TOKEN_URL: `${hevy}/api/token`, SA_HEVY_API_URL: hevy,
    }),
  ];
  let browser;
  try {
    await Promise.all([up(`${app}/healthz`), up(`${hevy}/oauth/authorize`)]);
    browser = await chromium.launch();
    await main(browser);
  } catch (error) {
    problems.push(error.message);
  } finally {
    await browser?.close();
    servers.forEach((s) => s.kill("SIGKILL")); // a graceful stop waits for work that is still running
    fs.rmSync(folder, { recursive: true, force: true });
  }
  for (const p of new Set(problems)) console.error(`FAIL ${p}`);
  process.exitCode = problems.length ? 1 : 0;
})();
