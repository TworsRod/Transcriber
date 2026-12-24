const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1200, height: 900 }, permissions: ["clipboard-read", "clipboard-write"] });
  const p = await ctx.newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message)); p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  await p.waitForTimeout(500);
  await p.goto("http://127.0.0.1:8765/#/settings"); await p.waitForSelector("#lv-adv"); await p.click("#lv-adv"); await p.waitForSelector("#copy-log");
  console.log("gpu line:", await p.textContent("#gpu-sum"));
  await p.click("#copy-log"); await p.waitForTimeout(800);
  const log = await p.inputValue("#share-out"); console.log(log.slice(0, 300));
  console.log("rollback row hidden:", await p.getAttribute("#rb-row", "hidden") !== null);
  await p.selectOption("#use_gpu", "off"); await p.waitForTimeout(400);
  const bad = /\/home\/|C:\\\\Users|root/i.test(log);
  console.log("personal info in output:", bad, "errors:", JSON.stringify(errors));
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
