// Settings: save / export / import controls exist and Save confirms.
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch(); const p = await (await b.newContext()).newPage();
  const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto("http://127.0.0.1:8765/?t=demo#/settings"); await p.waitForSelector("#save-settings");
  await p.click("#save-settings"); await p.waitForSelector("text=saved for this computer");
  const d = await p.evaluate(() => fetch("/api/settings/export").then((r) => r.json()));
  console.log("export ok:", d.live_transcriber_settings === 1 && !("backup_dir" in d), "errors:", JSON.stringify(errors)); await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
