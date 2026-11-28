// Opens the phone page in a browser with a fake microphone and checks audio reaches the computer and text comes back.
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--no-proxy-server"] });
  const desk = await (await b.newContext({ viewport: { width: 1200, height: 900 } })).newPage();
  const errors = []; desk.on("pageerror", (e) => errors.push(e.message));
  await desk.goto("http://127.0.0.1:8765/?t=demo"); await desk.waitForSelector("#go");
  await desk.click("#phone-open"); await desk.waitForSelector("#phone-stop svg, .phone-box .qr svg", { timeout: 15000 }).catch(() => {});
  await desk.waitForSelector(".phone-box"); await desk.screenshot({ path: "/tmp/shots/50-phone-panel.png" });
  const url = await desk.textContent(".link-text");
  console.log("phone link:", url.replace(/\/p\/.*/, "/p/<hidden>"));
  const ctx = await b.newContext({ ignoreHTTPSErrors: true, viewport: { width: 390, height: 780 }, permissions: ["microphone"] });
  const ph = await ctx.newPage(); ph.on("pageerror", (e) => errors.push("phone: " + e.message));
  await ph.goto(url.replace(/https:\/\/[^/:]+/, "https://127.0.0.1")); await ph.waitForSelector("#go");
  await ph.click("#go"); await ph.waitForSelector("#go.stop", { timeout: 15000 });
  console.log("phone state text:", await desk.textContent("#phone-state"));
  await ph.waitForFunction(() => document.querySelectorAll("#lines p:not(.part)").length > 0, null, { timeout: 60000 });
  console.log("phone shows:", (await ph.textContent("#lines p")).slice(0, 60));
  await ph.screenshot({ path: "/tmp/shots/51-phone-page.png" });
  await ph.click("#go"); await ph.waitForFunction(() => /Saved/.test(document.getElementById("status").textContent), null, { timeout: 15000 });
  console.log("stopped ok; errors:", JSON.stringify(errors));
  await desk.click("#phone-stop");
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
