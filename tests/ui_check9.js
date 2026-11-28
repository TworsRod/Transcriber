// Several imports at once: they queue, survive moving around and a page reload, and a waiting one can be cancelled.
const { chromium } = require("playwright");
const wav = (secs) => { const n = 16000 * secs, b = new ArrayBuffer(44 + n * 2), v = new DataView(b); const w = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  w(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); w(8, "WAVEfmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 16000, true); v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, "data"); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) v.setInt16(44 + i * 2, Math.round(Math.sin(i / 9) * 9000), true); return [...new Uint8Array(b)]; };
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1200, height: 900 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  const bytes = wav(3);
  for (const name of ["a.wav", "b.wav", "c.wav"]) await p.evaluate(async ([name, bytes]) => { await fetch(`/api/import?kind=audio&name=${name}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: new Uint8Array(bytes) }); }, [name, bytes]);
  await p.waitForFunction(() => document.querySelectorAll("#running .job").length === 3, null, { timeout: 15000 });
  console.log("running:", await p.$$eval("#running .job", (j) => j.map((x) => x.querySelector(".job-msg").textContent)));
  await p.goto("http://127.0.0.1:8765/#/settings"); await p.waitForTimeout(600);
  console.log("after moving to settings:", await p.$$eval("#running .job", (j) => j.length));
  await p.reload(); await p.waitForSelector("#running .job", { timeout: 15000 });
  console.log("after reload:", await p.$$eval("#running .job", (j) => j.length));
  await p.screenshot({ path: "/tmp/shots/60-running.png" });
  await p.click("#running .job:last-child [data-cancel]");
  await p.waitForFunction(() => document.querySelectorAll("#running .job").length === 2, null, { timeout: 15000 });
  console.log("after cancel: 2 left");
  await p.waitForFunction(() => document.querySelectorAll("#running .job").length === 0, null, { timeout: 90000 });
  const titles = await p.$$eval("#note-list .note-item .t", (x) => x.slice(0, 4).map((e) => e.textContent));
  console.log("done; newest notes:", titles, "errors:", JSON.stringify(errors));
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
