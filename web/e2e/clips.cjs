/**
 * Puts awkward clips through the real film screen: each must give a right result or a plain message, never a hang.
 *
 *   node web/e2e/clips.cjs [http://localhost:8000] [only,these,cases]
 *
 * Needs a running server, Playwright and ffmpeg. Every clip is made here from the synthetic demo set, whose true content is
 * known: three made reps and a missed one. Most cases use its first rep only, to keep the run short. Chromium is the only browser this runs in; the cases that remove an API stand in
 * for browsers that lack it, and say nothing about how Safari itself behaves.
 */
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("playwright");

const base = process.argv[2] ?? "http://localhost:8000";
const only = process.argv[3]?.split(",");
const demo = path.join(__dirname, "../public/demo/squat-synthetic.mp4");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "clips-"));
const PLATE = { x: 0.5, y: 0.242 };           // plate centre in the first frame of the demo set
const WHOLE_SET = "completed,completed,completed,failed";
const ONE_REP = "completed";
const FIRST_REP = ["-t", "4.4"];              // the first rep is over at 3.8 s, the second starts at 4.6 s
const H264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"];
const TURN = { 90: "transpose=1", 180: "hflip,vflip", 270: "transpose=2" };

const ffmpeg = (...args) => execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", ...args]);
/** One clip from the demo set, kept for the run. `sound` adds a tone. */
function make(name, output, sound = false) {
  const file = path.join(dir, name);
  const tone = ["-f", "lavfi", "-i", "sine=440", "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest"];
  if (!fs.existsSync(file)) ffmpeg("-i", demo, ...(sound ? tone : []), ...output, file);
  return file;
}
const firstRep = (name, ...output) => make(name, [...FIRST_REP, ...output]);
/** Pixels stored turned, with the turn recorded in the file, as a phone does. */
function turned(degrees) {
  const stored = firstRep(`stored-${degrees}.mp4`, "-vf", TURN[degrees], ...H264);
  const file = path.join(dir, `turned-${degrees}.mp4`);
  ffmpeg("-display_rotation", String(degrees), "-i", stored, "-c", "copy", file);
  return file;
}
function cut(name, source, share) {
  const file = path.join(dir, name);
  const bytes = fs.readFileSync(source);
  fs.writeFileSync(file, bytes.subarray(0, Math.round(bytes.length * share)));
  return file;
}
function write(name, text) {
  const file = path.join(dir, name);
  fs.writeFileSync(file, text);
  return file;
}

const remove = {
  // Safari documents this callback, but a page cannot rely on it firing for a paused video.
  silentFrames: () => { HTMLVideoElement.prototype.requestVideoFrameCallback = () => 0; },
  frames: () => { delete HTMLVideoElement.prototype.requestVideoFrameCallback; delete HTMLVideoElement.prototype.cancelVideoFrameCallback; },
  offscreen: () => { delete window.OffscreenCanvas; },
  storage: () => { Object.defineProperty(window, "indexedDB", { get() { throw new DOMException("refused", "SecurityError"); } }); delete window.caches; },
  // Low Power Mode refuses to play a video that nobody pressed play on.
  autoplay: () => { HTMLMediaElement.prototype.play = () => Promise.reject(new DOMException("refused", "NotAllowedError")); },
};

const opens = /cannot open/i;
const HEVC = ["-t", "2", "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-tag:v", "hvc1"];
const CASES = {
  "whole-set": { clip: () => demo, outcome: WHOLE_SET },
  "one-rep": { clip: () => firstRep("one.mp4", ...H264), outcome: ONE_REP },
  "rotated-90": { clip: () => turned(90), outcome: ONE_REP },
  "rotated-180": { clip: () => turned(180), outcome: ONE_REP },
  "rotated-270": { clip: () => turned(270), outcome: ONE_REP },
  landscape: { clip: () => firstRep("landscape.mp4", "-vf", "pad=1706:960:(ow-iw)/2:0:gray", ...H264), outcome: ONE_REP },
  "4k": { clip: () => firstRep("4k.mp4", "-vf", "scale=2160:3840", ...H264), outcome: ONE_REP },
  "120-fps": { clip: () => firstRep("120.mp4", "-vf", "minterpolate=fps=120:mi_mode=blend", ...H264), outcome: ONE_REP },
  "240-fps": { clip: () => firstRep("240.mp4", "-vf", "minterpolate=fps=240:mi_mode=blend", ...H264), outcome: ONE_REP },
  "variable-rate": { clip: () => firstRep("vfr.mp4", "-vf", "select='not(eq(mod(n\\,7)\\,3)+eq(mod(n\\,11)\\,5))'", "-fps_mode", "vfr", ...H264), outcome: ONE_REP },
  sound: { clip: () => make("sound.mp4", [...FIRST_REP, ...H264], true), outcome: ONE_REP },
  hevc: { clip: () => make("hevc.mp4", HEVC), message: opens },
  "hevc-with-sound": { clip: () => make("hevc-sound.mp4", HEVC, true), message: opens },
  "half-second": { clip: () => make("half.mp4", ["-t", "0.5", ...H264]), message: /too short/i },
  "text-file": { clip: () => write("notes.mp4", "squat 180x3\n".repeat(200)), message: opens },
  "cut-off-without-index": { clip: () => cut("no-index.mp4", make("back.mp4", H264), 0.5), message: opens },
  "cut-off": { clip: () => cut("cut-off.mp4", make("front.mp4", ["-c", "copy", "-movflags", "+faststart"]), 0.4), message: /cannot be read/i },
  "no-barbell": { clip: () => make("wall.mp4", [...FIRST_REP, "-vf", "drawbox=c=gray:t=fill,noise=alls=12:allf=t", ...H264]), message: /no rep was found/i },
  "no-frame-callback": { without: "frames", outcome: ONE_REP },
  "silent-frame-callback": { without: "silentFrames", outcome: ONE_REP },
  "no-offscreen-canvas": { without: "offscreen", outcome: ONE_REP },
  "no-storage": { without: "storage", outcome: ONE_REP },
  "low-power-mode": { without: "autoplay", outcome: ONE_REP },
  "90-seconds": { clip: () => make("90.mp4", ["-vf", "trim=end=4.4,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=90", "-t", "90", ...H264]), outcome: ONE_REP, wait: 900_000 },
};

async function open(context, clip) {
  const page = await context.newPage();
  page.setDefaultTimeout(20_000);
  await page.goto(`${base}/film`);
  await page.locator("input[type=file]").first().setInputFiles(clip);
  return page;
}

/** What the lifter ends up with: the outcomes of the reps, or the text of the message shown. */
async function run(page, { wait = 240_000 }) {
  const alert = page.locator(".notice");
  await alert.or(page.locator(".marker-box[data-ready]")).first().waitFor();
  if (await alert.count()) return { message: await alert.first().innerText() };
  await begin(page);
  return finish(page, wait);
}

async function begin(page) {
  await page.locator(".marker-box[data-ready]").waitFor();
  const box = await page.locator("video").first().boundingBox();
  await page.mouse.click(box.x + box.width * PLATE.x, box.y + box.height * PLATE.y);
  await page.getByRole("button", { name: "Read this set" }).click();
}

async function finish(page, wait = 240_000) {
  const alert = page.locator(".notice");
  await Promise.race([page.waitForURL(/\/film\/.+/, { timeout: wait }), alert.first().waitFor({ timeout: wait })]);
  if (!/\/film\/.+/.test(page.url())) return { message: await alert.first().innerText() };
  const id = new URL(page.url()).pathname.replace("/film/", "");
  const analysis = await page.evaluate((i) => fetch(`/api/analyses/${i}`).then((r) => r.json()), id);
  const stopped = analysis.issues.filter((i) => i.severity === "blocking").map((i) => i.message).join(" ");
  return stopped ? { message: stopped } : { outcome: analysis.reps.map((r) => r.outcome).join() };
}

const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); };
const percent = (page) => page.getByRole("progressbar").getAttribute("aria-valuenow").then(Number);
const under = (page) => page.waitForFunction(() => Number(document.querySelector("[role=progressbar]")?.getAttribute("aria-valuenow")) >= 10, null, { timeout: 120_000 });
const hide = (page, hidden) => page.evaluate((h) => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => h });
  document.dispatchEvent(new Event("visibilitychange"));
}, hidden);

/** Interruptions a phone brings. Each returns nothing when all is well and throws otherwise. */
const INTERRUPTIONS = {
  "cancel-while-loading": async (page) => {
    await page.route("**/*.task", () => {});            // a download that never finishes
    await begin(page);
    await page.waitForTimeout(3000);
    await page.getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("button", { name: "Read this set" }).waitFor({ timeout: 5000 });
  },
  "cancel-then-read-again": async (page) => {
    await begin(page);
    await under(page);
    await page.getByRole("button", { name: "Cancel" }).click();
    const go = page.getByRole("button", { name: "Read this set" });
    await go.waitFor({ timeout: 5000 });
    expect(await page.locator(".notice").count() === 0, "no error after a cancel");
    await go.click();
    expect((await finish(page)).outcome === ONE_REP, "a right result the second time");
  },
  "leave-in-the-middle": async (page) => {
    await begin(page);
    await under(page);
    await page.locator("a[href='/platform']").first().click();
    await page.waitForTimeout(3000);
    expect(new URL(page.url()).pathname === "/platform", "to stay on the page that was opened");
  },
  "lock-the-phone": async (page) => {
    let sent;
    page.on("request", (q) => { if (q.method() === "POST" && q.url().endsWith("/api/analyses")) sent = q.postDataJSON().tracked; });
    await begin(page);
    await under(page);
    await hide(page, true);
    await page.waitForTimeout(1500);
    const before = await percent(page);
    await page.waitForTimeout(3000);
    expect(await percent(page) === before, "no reading while the screen is off");
    await hide(page, false);
    expect((await finish(page)).outcome === ONE_REP, "a right result after the lock");
    const gaps = sent.frames.slice(1).map((f, i) => f.t - sent.frames[i].t);
    expect(Math.max(...gaps) < 0.05, `no frames lost to the lock, longest gap ${Math.max(...gaps).toFixed(3)} s`);
  },
  "lost-connection-then-second-clip": async (page) => {
    await page.route("**/api/analyses", (route) => (route.request().method() === "POST" ? route.abort() : route.continue()));
    await begin(page);
    const lost = await finish(page);
    expect(/could not be reached/.test(lost.message), `a message about the connection, got ${lost.message}`);
    await page.unroute("**/api/analyses");
    await page.getByRole("button", { name: "Read this set" }).click();
    await page.waitForURL(/\/film\/.+/, { timeout: 10_000 });   // far too short to read the clip again
    await page.goBack();
    await page.goto(`${base}/film`);
    await page.locator("input[type=file]").first().setInputFiles(CASES["rotated-90"].clip());
    expect((await run(page, {})).outcome === ONE_REP, "a right result for the second clip");
  },
};

(async () => {
  const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const entry = await context.newPage();
  await entry.goto(base);
  await entry.getByRole("button", { name: /synthetic lifter/i }).click();
  await entry.getByRole("heading", { name: "Your three lifts" }).waitFor();
  const cookies = await context.cookies();
  await context.close();
  let failed = 0;
  try {
    const interruptions = Object.entries(INTERRUPTIONS).map(([name, act]) => [name, { act }]);
    for (const [name, c] of [...Object.entries(CASES), ...interruptions]) {
      if (only && !only.includes(name)) continue;
      const own = await browser.newContext({ viewport: { width: 390, height: 844 } });
      await own.addCookies(cookies);
      if (c.without) await own.addInitScript(remove[c.without]);
      const start = Date.now();
      let got;
      try {
        const page = await open(own, (c.clip ?? CASES["one-rep"].clip)());
        page.on("pageerror", (e) => { got = { error: `exception: ${e.message}` }; });
        const end = await (c.act ? c.act(page) : run(page, c));
        got ??= end ?? {};
      } catch (error) {
        got = { error: error.message.split("\n")[0] };
      }
      const ok = !got.error && (c.act || (c.outcome ? got.outcome === c.outcome : !!got.message && c.message.test(got.message)));
      if (!ok) failed++;
      const said = got.error ?? got.message?.replace(/\s+/g, " ") ?? (got.outcome === undefined ? "" : `reps: ${got.outcome}`);
      console.log(`${ok ? "ok  " : "FAIL"} ${name} (${((Date.now() - start) / 1000).toFixed(1)} s) ${said}`);
      await own.close();
    }
  } finally {
    await browser.close();
    fs.rmSync(dir, { recursive: true, force: true });
  }
  process.exitCode = failed ? 1 : 0;
})();
