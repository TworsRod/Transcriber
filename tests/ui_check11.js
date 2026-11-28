const { chromium } = require("playwright");  // run against: LT_DEMO_SLIDES=1 python tests/ui_demo.py
(async () => {
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1200, height: 900 } }); await ctx.grantPermissions([]);
  const p = await ctx.newPage(); const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector(".note-item");
  await p.click(".note-item >> nth=0"); await p.waitForSelector("#more");
  await p.click("#more"); await p.click('[data-p="factcheck"]'); await p.waitForSelector("[data-fix]");
  console.log("suggestion:", await p.$eval("#fc li span", (e) => e.textContent.slice(0, 80)));
  await p.screenshot({ path: "/tmp/shots/80-factcheck.png" });
  await p.click("[data-fix]"); await p.waitForSelector("#fc .hint");
  console.log("after fix:", await p.$eval("#fc .hint", (e) => e.textContent.slice(0, 40)));
  // captions
  await p.goto("http://127.0.0.1:8765/#/"); await p.waitForSelector("#go"); await p.click("#go"); await p.waitForSelector("#caps");
  const [pop] = await Promise.all([ctx.waitForEvent("page"), p.click("#caps")]);
  await p.waitForTimeout(3000);
  console.log("caption window text:", JSON.stringify((await pop.textContent("body")).slice(0, 100)));
  await pop.screenshot({ path: "/tmp/shots/81-captions.png" });
  await p.click("#stop"); await p.waitForTimeout(800);
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
