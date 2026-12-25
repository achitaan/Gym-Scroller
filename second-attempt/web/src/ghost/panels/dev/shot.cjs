// Dev only: node shot.cjs OUTDIR case[:theme[:width[:only]]] ...
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(), [out, ...jobs] = process.argv.slice(2);
  for (const j of jobs) {
    const [c, theme = "light", w = "1440", only = ""] = j.split(":");
    const p = await b.newPage({ viewport: { width: +w, height: 900 } });
    p.on("console", (m) => m.type() === "error" && console.log(j, m.text())); p.on("pageerror", (e) => console.log(j, e.message));
    await p.goto(`http://localhost:5175/?case=${c}&theme=${theme}${only ? `&only=${only}` : ""}`);
    await p.waitForSelector("section"); await p.waitForTimeout(400);
    const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    if (over > 0) console.log(j, "overflows by", over);
    await p.screenshot({ path: `${out}/${c}-${theme}-${w}${only && "-" + only}.png`, fullPage: true }); await p.close();
  }
  await b.close();
})();
