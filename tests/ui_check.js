// Drives the demo app in a real browser, takes screenshots and checks for errors.
// Run:  NODE_PATH=/opt/node-tools/node_modules node tests/ui_check.js <outdir>
const { chromium } = require("playwright");
const out = process.argv[2] || "/tmp/shots";
const base = "http://127.0.0.1:8765/?t=demo";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1200, height: 800 }, deviceScaleFactor: 2 });
  const p = await ctx.newPage();
  const errors = [];
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  p.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  const shot = (n) => p.screenshot({ path: `${out}/${n}.png` });
  await p.goto(base); await p.waitForSelector(".note-item"); await sleep(400);
  await shot("1-home");
  await p.click("#chg"); await shot("1b-home-options"); await p.click("#chg");
  // an existing note
  await p.click(".note-item >> nth=0"); await p.waitForSelector(".notes h2"); await sleep(300);
  await shot("2-note");
  await p.click('[data-t="transcript"]'); await sleep(200); await shot("3-transcript");
  await p.click("#share"); await shot("3b-share-menu"); await p.keyboard.press("Escape");
  // record
  await p.click("#rail-new"); await p.waitForSelector("#go");
  await p.click("#go"); await p.waitForSelector("#stop", { timeout: 15000 });
  await p.waitForSelector(".line.interim", { timeout: 20000 }); await sleep(900);
  await shot("4-recording-typing");
  await p.waitForSelector("#tr .line", { timeout: 25000 }); await sleep(2500);
  await shot("5-recording-lines");
  await p.click("#stop");
  await p.waitForSelector(".notes.caret", { timeout: 20000 }); await sleep(500);
  await shot("6-notes-writing");
  await p.waitForFunction(() => !document.querySelector(".notes.caret") && document.querySelector(".notes h2"), null, { timeout: 30000 });
  await sleep(600); await shot("7-notes-done");
  // audio replay
  await p.click('[data-t="transcript"]'); await p.waitForSelector("#aud");
  const hasAudio = await p.evaluate(() => !!document.querySelector(".has-audio"));
  await p.click(".line .time >> nth=1"); await sleep(800);
  const t = await p.evaluate(() => document.querySelector("#aud").currentTime);
  console.log("audio ok:", hasAudio, "currentTime after click:", t.toFixed(2));
  await shot("8-audio");
  // ask + translate
  await p.fill("#q", "What is the liability?"); await p.click("#ask-form button"); await p.waitForSelector(".answer .src, .answer:not(:has(.caret))", { timeout: 10000 }); await sleep(300);
  await shot("9-ask");
  await p.click("#more"); await p.click('[data-p="translate"]'); await shot("9b-translate-panel");
  // other pages
  await p.goto(base + "#/settings"); await sleep(300); await shot("10-settings");
  await p.goto(base + "#/modules"); await p.waitForSelector("#newmod"); await p.fill("#nm", "ACC201"); await p.click("#newmod button"); await sleep(600); await shot("11-modules");
  await p.goto(base + "#/ask"); await sleep(200); await shot("12-ask");
  // dark + mobile
  const dctx = await b.newContext({ viewport: { width: 1200, height: 800 }, deviceScaleFactor: 2, colorScheme: "dark" });
  const d = await dctx.newPage(); await d.goto(base); await d.waitForSelector(".note-item"); await d.click(".note-item >> nth=1"); await d.waitForSelector(".notes h2"); await sleep(300);
  await d.screenshot({ path: `${out}/13-dark-note.png` });
  const mctx = await b.newContext({ viewport: { width: 390, height: 800 }, deviceScaleFactor: 2 });
  const m = await mctx.newPage(); await m.goto(base); await m.waitForSelector("#go"); await m.screenshot({ path: `${out}/14-mobile-home.png` });
  await m.click("#menu-btn"); await sleep(300); await m.screenshot({ path: `${out}/15-mobile-list.png` });
  await m.click(".note-item >> nth=0"); await m.waitForSelector(".notes h2"); await sleep(300); await m.screenshot({ path: `${out}/16-mobile-note.png` });
  const hscroll = await m.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  console.log("mobile horizontal scroll:", hscroll);
  console.log("console errors:", JSON.stringify(errors));
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
