/**
 * Weighs what a phone downloads on a first visit to each screen, and fails when a screen outgrows its budget or loads
 * the 3D, pose or plate-detector code before anyone asked for it. Needs a server running a build made with `npm run build`.
 *
 *   node web/e2e/budget.cjs [http://localhost:8000] [--slow]
 *
 * Every screen is opened with an empty cache. `--slow` also times it on a processor four times slower and a slow 4G line
 * (562 ms per request, 1.47 Mbit/s: the figures Lighthouse applies). Timings and layout shift are printed, not judged:
 * they depend on this machine. A good layout shift is below 0.1.
 */
const { chromium } = require("playwright");

const args = process.argv.slice(2);
const slow = args.includes("--slow");
const base = args.find((a) => !a.startsWith("--")) ?? "http://localhost:8000";
const KB = 1000;
const QUIET_MS = 1500;       // no request for this long means the first visit is over

// Kilobytes over the wire, headers included. Video is streamed while it plays, so it is reported apart. `shows` is the text that means the screen is ready to read.
const SCREENS = [
  { name: "welcome", path: "/", signedIn: false, budget: 215, shows: /synthetic lifter/i },
  { name: "today", path: "/", budget: 230, shows: "Your three lifts" },
  { name: "film", path: "/film", budget: 330, shows: /film|choose/i },
  { name: "finding", path: "/film/demo-analysis", budget: 335, shows: /failed at about/i },
  { name: "tests", path: "/tests", budget: 225, shows: /test/i },
  { name: "coach", path: "/coach", budget: 225, shows: "What each app gets" },
  { name: "platform", path: "/platform", budget: 225, shows: "Opener" },
];
// Up to tens of megabytes. They may only load once someone has chosen a video or opened a 3D view.
const HEAVY = /\.wasm$|\/wasm\/|\/models\/|\.worker-|\/scene-/;
const SLOW_4G = { offline: false, latency: 562.5, downloadThroughput: 1_474_560 / 8, uploadThroughput: 675_000 / 8 };

const kind = (url) => {
  const p = new URL(url).pathname;
  return p.startsWith("/api/") ? "data" : p.endsWith(".js") ? "script" : p.endsWith(".css") ? "style" : p.endsWith(".woff2") ? "font" : p.startsWith("/demo/") ? "video" : "other";
};

async function visit(browser, screen, cookies) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  try {
    if (screen.signedIn !== false) await context.addCookies(cookies);
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    if (slow) {
      await cdp.send("Network.emulateNetworkConditions", SLOW_4G);
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
    }
    await page.addInitScript(() => {
      window.seen = { shift: 0, lcp: 0, moved: [] };
      const label = ({ node: n }) => (n?.nodeType === 1 ? `${n.localName}${n.classList[0] ? `.${n.classList[0]}` : ""}` : "text");
      new PerformanceObserver((l) => l.getEntries().forEach((e) => {
        if (e.hadRecentInput) return;
        window.seen.shift += e.value;
        window.seen.moved.push(`${e.value.toFixed(3)} at ${e.startTime.toFixed(0)} ms: ${e.sources.map(label).join(" ")}`);
      })).observe({ type: "layout-shift", buffered: true });
      new PerformanceObserver((l) => l.getEntries().forEach((e) => { window.seen.lcp = e.startTime; })).observe({ type: "largest-contentful-paint", buffered: true });
    });
    const urls = new Map(), open = new Set(), bytes = {}, heavy = [];
    let changed = Date.now();
    const settle = (id) => { open.delete(id); changed = Date.now(); };
    cdp.on("Network.requestWillBeSent", (e) => { urls.set(e.requestId, e.request.url); open.add(e.requestId); changed = Date.now(); });
    cdp.on("Network.loadingFailed", (e) => settle(e.requestId));
    cdp.on("Network.loadingFinished", (e) => {
      settle(e.requestId);
      const url = urls.get(e.requestId);
      if (/^https?:/.test(url ?? "")) bytes[kind(url)] = (bytes[kind(url)] ?? 0) + e.encodedDataLength;
    });
    // Workers answer to their own target, so the page is asked about these instead of the protocol session.
    page.on("request", (r) => { if (HEAVY.test(r.url())) heavy.push(new URL(r.url()).pathname); });

    const start = Date.now();
    await page.goto(base + screen.path, { waitUntil: "commit", timeout: 60_000 });
    await page.locator("main").getByText(screen.shows).first().waitFor({ timeout: 60_000 });
    const ready = Date.now() - start;
    while (Date.now() - start < 60_000 && (open.size || Date.now() - changed < QUIET_MS)) await page.waitForTimeout(100);
    const seen = await page.evaluate(() => ({ ...window.seen, fcp: performance.getEntriesByName("first-contentful-paint")[0]?.startTime ?? 0 }));
    const { video = 0, ...rest } = bytes;
    return { bytes: rest, video, heavy, ready, ...seen, total: Object.values(rest).reduce((a, b) => a + b, 0) };
  } finally {
    await context.close();
  }
}

async function demoCookies(browser) {
  const context = await browser.newContext();
  const response = await context.request.post(`${base}/api/auth/demo`);
  if (!response.ok()) throw new Error(`the demo did not open: ${response.status()}`);
  const { csrf_token: csrf } = await response.json();
  return { cookies: await context.cookies(), leave: () => context.request.post(`${base}/api/auth/disconnect`, { headers: { "X-CSRF-Token": csrf } }) };
}

(async () => {
  const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
  const problems = [];
  try {
    const { cookies, leave } = await demoCookies(browser);
    for (const screen of SCREENS) {
      const r = await visit(browser, screen, cookies);
      const parts = Object.entries(r.bytes).map(([k, v]) => `${k} ${(v / KB).toFixed(0)}`).join(", ");
      const times = slow ? `  first paint ${r.fcp.toFixed(0)} ms, largest ${r.lcp.toFixed(0)} ms, readable ${r.ready} ms` : "";
      console.log(`${screen.name.padEnd(9)} ${(r.total / KB).toFixed(0).padStart(4)} of ${screen.budget} KB  (${parts})${r.video ? ` + video ${(r.video / KB).toFixed(0)}` : ""}  shift ${r.shift.toFixed(3)}${times}`);
      if (r.shift > 0.1) console.log(`          moved: ${r.moved.join("; ")}`);
      if (r.total > screen.budget * KB) problems.push(`${screen.name} downloads ${(r.total / KB).toFixed(0)} KB, over its budget of ${screen.budget} KB`);
      for (const p of new Set(r.heavy)) problems.push(`${screen.name} loads ${p} before anyone asked for it`);
    }
    await leave();
  } catch (error) {
    problems.push(error.message.split("\n")[0]);
  } finally {
    await browser.close();
  }
  for (const p of problems) console.error(`FAIL ${p}`);
  process.exitCode = problems.length ? 1 : 0;
})();
