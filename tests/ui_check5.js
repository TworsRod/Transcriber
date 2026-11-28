const { chromium } = require("playwright");
const base = "http://127.0.0.1:8765/?t=demo";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1200, height: 860 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await p.goto(base); await p.waitForSelector(".note-item"); await p.click(".note-item >> nth=0"); await p.waitForSelector(".notes h2");
  await p.click('[data-t="transcript"]'); await p.dblclick("#tr .line >> nth=2 >> div"); await p.fill("#fx", "Now almost every lease creates a right of use asset and a lease debt.");
  await p.keyboard.press("Enter"); await p.waitForSelector(".toast"); console.log("toast:", await p.textContent(".toast"));
  await p.click("#more"); await p.click('[data-p="polish"]'); await p.click("#do"); await p.waitForFunction(() => !document.querySelector(".writing"), null, { timeout: 20000 }); await sleep(800);
  console.log("lines after polish:", await p.locator("#tr .line").count());
  await p.goto(base + "#/settings"); await p.waitForSelector("#accent"); console.log("accent opt:", await p.locator("#accent option").count());
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
