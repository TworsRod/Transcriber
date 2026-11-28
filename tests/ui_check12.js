const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1100, height: 900 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector(".note-item");
  await p.evaluate(() => fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ onboarded: true, seen_version: "2.13.0" }) }));
  await p.reload(); await p.waitForSelector("#go");
  const wn = await p.isVisible("#wn-done"); console.log("whats new shown:", wn);
  await p.screenshot({ path: "/tmp/shots/92-whatsnew.png" });
  if (wn) { await p.click("#wn-done"); await p.reload(); await p.waitForSelector("#go"); console.log("gone after Got it:", !(await p.isVisible("#wn-done"))); }
  const before = await p.locator(".note-item").count();
  await p.click(".note-item >> nth=1"); await p.waitForSelector("#more"); await p.click("#more"); await p.click('[data-p="delete"]');
  await p.waitForSelector(".toast button"); await p.waitForTimeout(400);
  console.log("notes after delete:", await p.locator(".note-item").count(), "of", before);
  await p.screenshot({ path: "/tmp/shots/93-undo.png" });
  await p.click(".toast button"); await p.waitForTimeout(800);
  console.log("notes after undo:", await p.locator(".note-item").count());
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
