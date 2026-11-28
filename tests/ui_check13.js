const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1100, height: 800 } })).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo"); await p.waitForSelector("#go");
  const drop = (name, type) => p.evaluate(({ name, type }) => { const dt = new DataTransfer(); dt.items.add(new File(["hello world. this is a transcript."], name, { type })); const o = { dataTransfer: dt, bubbles: true, cancelable: true }; document.body.dispatchEvent(new DragEvent("dragover", o)); document.body.dispatchEvent(new DragEvent("drop", o)); }, { name, type });
  await p.evaluate(() => document.body.dispatchEvent(Object.assign(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: (() => { const d = new DataTransfer(); d.items.add(new File(["x"], "a.txt")); return d; })() }))));
  console.log("overlay while dragging:", await p.evaluate(() => document.body.classList.contains("dragging")));
  await drop("lecture-notes.txt", "text/plain"); await p.waitForTimeout(1500);
  console.log("went to a note:", (await p.evaluate(() => location.hash)).startsWith("#/n/"), "overlay cleared:", !(await p.evaluate(() => document.body.classList.contains("dragging"))));
  await drop("weird.xyz", "application/x"); await p.waitForTimeout(300);
  console.log("toast:", await p.$$eval(".toast", (t) => t.map((x) => x.textContent).slice(-1)));
  console.log("errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
