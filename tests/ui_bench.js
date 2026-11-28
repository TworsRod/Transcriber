// How the window copes with a 3,000-line transcript.  NODE_PATH=/opt/node-tools/node_modules node tests/ui_bench.js
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1200, height: 800 } })).newPage();
  await p.goto("http://127.0.0.1:8766/?t=demo"); await p.waitForSelector(".note-item");
  const open = await p.evaluate(async () => {
    const t0 = performance.now(); const id = S.sessions.find((m) => m.module === "LONG").id; location.hash = "#/n/" + id;
    await new Promise((r) => { const i = setInterval(() => { if (document.querySelectorAll("#tr .line").length >= 3000) { clearInterval(i); r(); } }, 5); });
    return performance.now() - t0; });
  await p.click('[data-t="transcript"]').catch(() => {});
  const append = await p.evaluate(() => {
    S.N.data.live = true; S.N.tab = "transcript"; paintBody();
    const t0 = performance.now(); const base = S.N.data.segments.length;
    for (let i = 0; i < 50; i++) on({ type: "segment", index: base + i, segment: { t0: 20000 + i * 4, t1: 20003 + i * 4, text: "One more spoken line arrives.", source: "Mic", speaker: "" } });
    return (performance.now() - t0) / 50; });
  const typing = await p.evaluate(() => { setTarget("Mic", "words being typed right now"); const t0 = performance.now(); for (let i = 0; i < 100; i++) paintInterim(); return (performance.now() - t0) / 100; });
  console.log(`open a 3,000-line note:        ${open.toFixed(0)} ms`);
  console.log(`one new line arrives:          ${append.toFixed(1)} ms`);
  console.log(`live-typing refresh:           ${typing.toFixed(2)} ms`);
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
