/** Builds the vision module, then runs every job of a plan in Chromium: node track.cjs jobs.json port [web folder] */
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

const web = path.resolve(process.argv[4] ?? path.join(__dirname, "../../web"));
const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const port = Number(process.argv[3]);
const dist = path.join(path.dirname(process.argv[2]), "dist");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm", ".mp4": "video/mp4" };

/** The lab page as production code, so an edit elsewhere cannot reload the page in the middle of a clip. */
async function build() {
  const vite = await import(pathToFileURL(path.join(web, "node_modules/vite/dist/node/index.js")).href);
  await vite.build({
    configFile: path.join(web, "vite.config.ts"), root: web, logLevel: "error",
    build: { outDir: dist, emptyOutDir: true, rollupOptions: { input: path.join(web, "vision-lab.html") } },
  });
}

function serve() {
  const server = http.createServer((req, res) => {
    const name = decodeURIComponent(new URL(req.url, "http://localhost").pathname);
    const job = name.startsWith("/clip/") ? jobs[Number(name.slice(6))] : null;
    const file = job ? job.video : path.join(dist, path.normalize(name));
    fs.readFile(file, (err, body) => {
      res.writeHead(err ? 404 : 200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" });
      res.end(err ? "" : body);
    });
  });
  return new Promise((resolve) => server.listen(port, "127.0.0.1", () => resolve(server)));
}

(async () => {
  await build();
  const server = await serve();
  const browser = await chromium.launch();
  try {
    for (const [index, job] of jobs.entries()) {
      const page = await browser.newPage();
      await page.goto(`http://127.0.0.1:${port}/vision-lab.html`);
      await page.waitForFunction(() => window.lab);
      const answer = await page.evaluate(async ({ index, x, y, fps }) => {
        const { vision, video, open } = window.lab;
        await open(URL.createObjectURL(await (await fetch(`/clip/${index}`)).blob()));
        // A person taps a picture they can see, so wait until the first frame has been painted.
        await new Promise((resolve) => { video.requestVideoFrameCallback(resolve); video.currentTime = 0.001; });
        const seed = vision.refineTap(video, x, y), started = performance.now();
        const tracked = await vision.trackSet({ video, lift: "squat", seed, seedTime: video.currentTime, plateDiameterM: 0.45, targetFps: fps });
        return { seed, tracked, seconds: (performance.now() - started) / 1000 };
      }, { index, ...job });
      fs.writeFileSync(job.out, JSON.stringify(answer));
      console.log(`${job.name}: ${answer.tracked.frames.length} frames, ${answer.seconds.toFixed(1)} s`);
      await page.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
})().catch((err) => { console.error(err); process.exit(1); });
