const { chromium } = require("playwright");
const out = process.argv[2] || "/tmp/shots";
const base = "http://127.0.0.1:8765/?t=demo";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1200, height: 860 }, deviceScaleFactor: 2, acceptDownloads: true });
  const p = await ctx.newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await p.goto(base); await p.waitForSelector("#go");
  await p.keyboard.press("Alt+KeyR"); await p.waitForSelector("#stop", { timeout: 15000 });
  await p.click('[data-t="transcript"]'); await p.waitForSelector("#tr .line", { timeout: 25000 });
  await p.keyboard.press("Alt+KeyF"); await sleep(400);
  await p.click("#recap"); await p.waitForSelector("#recap-out .answer ul, #recap-out .answer p", { timeout: 8000 }); await sleep(300);
  await p.screenshot({ path: `${out}/40-flag-recap.png` });
  await p.keyboard.press("Alt+KeyR"); await p.waitForFunction(() => document.querySelector(".notes h2") && !document.querySelector(".notes.caret"), null, { timeout: 40000 });
  // history + ics
  await p.click("#more"); await p.click('[data-p="history"]'); await sleep(600); await p.screenshot({ path: `${out}/41-history.png` });
  await p.keyboard.press("Escape");
  await p.click("#share"); const [dl] = await Promise.all([p.waitForEvent("download", { timeout: 15000 }), p.click("#ics")]);
  console.log("ics file:", dl.suggestedFilename());
  // search jump
  await p.fill("#search", "present value"); await p.waitForSelector(".hit-text", { timeout: 8000 }); await p.screenshot({ path: `${out}/42-search.png`, clip: { x: 0, y: 0, width: 300, height: 400 } });
  await p.click(".note-item >> nth=0"); await p.waitForSelector(".line.playing", { timeout: 8000 });
  console.log("jumped, tab:", await p.getAttribute('.tab[aria-selected="true"]', "data-t"), "hash:", await p.evaluate(() => location.hash));
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
