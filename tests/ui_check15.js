// Live speaker labels: a "speaker" event lands on the right line (renaming is covered by ui_check14); the Settings switch exists.
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1100, height: 800 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  await p.click("#go"); await p.waitForSelector("#stop"); await p.click('[data-t="transcript"]').catch(() => {});
  await p.waitForSelector("#tr .who", { timeout: 15000 });
  const seg = await p.evaluate(() => { const g = S.N.data.segments[0]; return { source: g.source, t0: g.t0 }; });
  await p.evaluate((g) => on({ type: "speaker", source: g.source, t0: g.t0, speaker: "Speaker 1" }), seg);
  await p.waitForFunction(() => [...document.querySelectorAll("#tr .who")].some((w) => w.textContent === "Speaker 1"), null, { timeout: 5000 });
  console.log("label landed: ok");
  await p.click("#stop"); await p.waitForTimeout(1500);
  await p.goto("http://127.0.0.1:8765/?t=demo#/settings"); await p.waitForSelector("#live_speakers", { state: "attached" });
  console.log("setting present, advanced-only:", await p.evaluate(() => !!document.querySelector('[data-level="adv"] #live_speakers')));
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
