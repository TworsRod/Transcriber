const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1200, height: 1000 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  await p.click("#chg"); console.log("slides checkbox:", await p.isVisible("#use-slides"));
  await p.screenshot({ path: "/tmp/shots/70-home-slides.png" });
  await p.click('.note-item:has-text("Lease accounting")'); await p.waitForSelector(".chapters");
  await p.click(".chapters summary"); console.log("chapters:", await p.$$eval(".chapters li", (l) => l.map((x) => x.textContent.trim())));
  await p.screenshot({ path: "/tmp/shots/71-chapters.png" });
  await p.click('.chapters li:nth-child(2) a'); await p.waitForSelector(".line.playing", { timeout: 8000 });
  console.log("jumped to transcript:", await p.getAttribute('.tab[aria-selected="true"]', "data-t"));
  await p.click('[data-t="slides"]'); await p.waitForSelector(".slide img");
  await p.waitForTimeout(1200); console.log("slides:", await p.$$eval(".slide", (s) => s.length), "loaded:", await p.$$eval(".slide img", (i) => i.every((x) => x.naturalWidth > 0)));
  await p.screenshot({ path: "/tmp/shots/72-slides.png" });
  await p.goto("http://127.0.0.1:8765/#/settings"); await p.waitForSelector("#lv-adv"); await p.click("#lv-adv"); await p.waitForSelector("#tray");
  console.log("tray option:", await p.isChecked("#tray"), "chapters option:", await p.isChecked("#auto_chapters"));
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
