/**
 * Walks the whole loop in a real browser against a running server, as the synthetic lifter.
 *
 *   node web/e2e/smoke.cjs [http://localhost:8000] [folder for screenshots]
 *
 * Fails on a broken step, an error in the console, a failed request, or any request that leaves the server.
 */
const path = require("node:path");
const { chromium } = require("playwright");

const base = process.argv[2] ?? "http://localhost:8000";
const shots = process.argv[3];
const clip = path.join(__dirname, "../public/demo/squat-synthetic.webm");
const problems = [];

function watch(page) {
  // The TensorFlow Lite runtime inside MediaPipe reports its start-up on the error channel.
  page.on("console", (m) => m.type() === "error" && !m.text().startsWith("INFO:") && problems.push(`console: ${m.text().slice(0, 200)}`));
  page.on("pageerror", (e) => problems.push(`exception: ${e.message}`));
  page.on("response", (r) => r.status() >= 400 && problems.push(`${r.status()} ${r.url()}`));
  page.context().on("request", (r) => {
    if (/^https?:/.test(r.url()) && new URL(r.url()).origin !== new URL(base).origin) problems.push(`left the server: ${r.url()}`);
  });
}

async function step(name, run) {
  const start = Date.now();
  await run();
  console.log(`ok  ${name} (${((Date.now() - start) / 1000).toFixed(1)} s)`);
}

const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); };

async function main(browser) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: shots ? 2 : 1 });
  const page = await context.newPage();
  page.setDefaultTimeout(20_000);
  watch(page);
  const shoot = async (name) => { if (shots) { await page.waitForTimeout(700); await page.screenshot({ path: path.join(shots, `${name}.png`) }); } };
  const get = (url) => page.evaluate((u) => fetch(`/api${u}`).then((r) => r.json()), url);

  await step("enter as the synthetic lifter", async () => {
    await page.goto(base);
    await page.getByRole("button", { name: /synthetic lifter/i }).click();
    await page.getByRole("heading", { name: "Your three lifts" }).waitFor();
    expect((await get("/coach")).recommendations.length > 0, "a recommendation");
    await shoot("1-today");
  });

  await step("film a set on the device", async () => {
    await page.goto(`${base}/film`);
    await page.locator("input[type=file]").first().setInputFiles(clip);
    const video = page.locator("video").first();
    await video.waitFor();
    await page.waitForTimeout(1500);
    const box = await video.boundingBox();
    await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.242);
    // A weight from the log goes when its set does. If it stayed, it would pass for one the lifter typed.
    const logged = page.getByLabel(/Which logged set/), weight = page.getByLabel(/^Weight on the bar/);
    const undo = { "no logged set": () => logged.selectOption({ index: 0 }), "another lift": () => page.getByRole("radio", { name: "Bench" }).check() };
    for (const [how, go] of Object.entries(undo)) {
      await logged.selectOption({ index: 1 });
      expect(Number(await weight.inputValue()) > 0, "the weight of the logged set");
      await go();
      const gone = page.waitForFunction((field) => field.value === "", await weight.elementHandle(), { timeout: 2000 });    // the field follows a frame later
      expect(await gone.catch(() => false), `no weight left after choosing ${how}`);
    }
    await page.getByRole("radio", { name: "Squat" }).check();
    await page.getByRole("button", { name: "Read this set" }).click();
    await page.waitForURL(/\/film\/.+/, { timeout: 120_000 });
    const analysis = await get(new URL(page.url()).pathname.replace("/film/", "/analyses/"));
    const outcomes = analysis.reps.map((r) => r.outcome).join();
    expect(outcomes === "completed,completed,completed,failed", `three makes and a miss, got ${outcomes}`);
    expect(analysis.reconstruction, "a 3D reconstruction from the tracked pose");
  });

  await step("open the finding", async () => {
    await page.goto(`${base}/film/demo-analysis`);
    await page.getByRole("heading", { name: /failed at about/i }).waitFor();
    await page.getByRole("button", { name: "Show the moment" }).click();
    await shoot("2-finding");
  });

  await step("turn it into a test and edit the routine", async () => {
    await page.getByRole("button", { name: "Test a fix" }).first().click();
    await page.waitForURL(/\/tests\/.+/);
    await page.getByRole("button", { name: /^start/i }).first().click();
    const before = await get("/routines");
    await page.getByRole("button", { name: "Put it in my routine" }).click();
    await page.getByRole("button", { name: "Show me the change" }).click();
    await page.getByRole("button", { name: /^apply/i }).waitFor();
    expect(JSON.stringify(await get("/routines")) === JSON.stringify(before), "no change before Apply");
    await page.getByRole("button", { name: /^apply/i }).click();
    await page.getByText(/nothing was sent to hevy/i).waitFor();
    const count = (routines) => routines.reduce((n, r) => n + r.exercises.length, 0);
    expect(count(await get("/routines")) === count(before) + 1, "one added exercise");
  });

  await step("plan the meet", async () => {
    await page.goto(`${base}/platform`);
    await page.getByText("Opener").first().waitFor();
    await shoot("3-platform");
  });

  await step("leave and delete everything", async () => {
    await page.goto(`${base}/account`);
    const csrf = (await get("/session")).csrf_token;
    const status = await page.evaluate((t) => fetch("/api/auth/disconnect", { method: "POST", headers: { "X-CSRF-Token": t } }).then((r) => r.status), csrf);
    expect(status === 204, "204 from disconnect");
    expect((await get("/session")).authenticated === false, "no session");
  });
}

(async () => {
  const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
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
