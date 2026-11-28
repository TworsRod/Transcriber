const { chromium } = require("playwright");
const out = process.argv[2] || "/tmp/shots";
const base = "http://127.0.0.1:8765/?t=demo";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1200, height: 900 }, deviceScaleFactor: 2 })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await p.goto(base + "#/settings"); await p.waitForSelector("#lv-adv"); await p.click("#lv-adv"); await p.waitForSelector("#selftest");
  await p.click("#selftest"); await p.waitForSelector("#selftest-out li strong", { timeout: 30000 }); await sleep(300);
  await p.locator("#selftest").scrollIntoViewIfNeeded(); await p.screenshot({ path: `${out}/30-test-setup.png` });
  await p.locator("#wipe").scrollIntoViewIfNeeded(); await sleep(300); await p.screenshot({ path: `${out}/31-privacy.png` });
  await p.goto(base); await p.waitForSelector("#go"); await p.click("#go"); await p.waitForSelector("#level", { timeout: 15000 }); await sleep(2500);
  console.log("title:", await p.title(), "level width:", await p.evaluate(() => document.querySelector("#level").style.width));
  await p.screenshot({ path: `${out}/32-meter.png`, clip: { x: 230, y: 0, width: 970, height: 260 } });
  await p.click("#stop"); await sleep(1500);
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
