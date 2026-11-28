const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1100, height: 800 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  if (!(await p.isChecked("#use-mic"))) await p.check("#use-mic");
  if (!(await p.isChecked("#use-comp"))) await p.check("#use-comp");
  await p.click("#go"); await p.waitForSelector("#stop"); await p.click('[data-t="transcript"]').catch(() => {});
  await p.waitForSelector("#tr .who", { timeout: 15000 });
  const before = await p.$$eval("#tr .who", (w) => w.map((x) => x.textContent));
  console.log("labels while recording:", JSON.stringify([...new Set(before)]));
  await p.click("#tr .who >> nth=0"); await p.fill(".who-edit", "Rod"); await p.press(".who-edit", "Enter"); await p.waitForTimeout(800);
  console.log("after rename:", JSON.stringify([...new Set(await p.$$eval("#tr .who", (w) => w.map((x) => x.textContent)))]));
  await p.screenshot({ path: "/tmp/shots/95-rename-live.png" });
  await p.click("#stop"); await p.waitForTimeout(1500); await p.click('[data-t="transcript"]'); await p.waitForSelector("#tr .who");
  console.log("still named after stop:", JSON.stringify([...new Set(await p.$$eval("#tr .who", (w) => w.map((x) => x.textContent)))]));
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
