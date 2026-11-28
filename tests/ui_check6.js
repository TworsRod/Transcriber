const { chromium } = require("playwright");
const out = process.argv[2] || "/tmp/shots", base = "http://127.0.0.1:8765/?t=demo";
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1200, height: 860 }, deviceScaleFactor: 1.5 })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await p.goto(base); await p.waitForSelector(".onboard"); await p.screenshot({ path: `${out}/50-onboarding.png` });
  await p.click("#ob-done"); await p.goto(base + "#/settings"); await p.waitForSelector("#ui_text");
  await p.selectOption("#ui_text", "large"); await p.check("#ui_contrast");
  console.log("root text:", await p.evaluate(() => document.documentElement.dataset.text + "/" + document.documentElement.dataset.contrast));
  console.log("ai hint:", await p.textContent("#ai-hint"));
  await p.locator("#ui_text").scrollIntoViewIfNeeded(); await p.screenshot({ path: `${out}/51-display-large.png` });
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
