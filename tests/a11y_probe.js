// Quick accessibility probe: unnamed controls, unlabeled inputs, tiny targets, low contrast, in light and dark.
const { chromium } = require("playwright");
const base = "http://127.0.0.1:8765/?t=demo";
const lumSrc = `(c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }`;
(async () => {
  const b = await chromium.launch();
  for (const scheme of ["light", "dark"]) {
    const ctx = await b.newContext({ viewport: { width: 1200, height: 860 }, colorScheme: scheme });
    const p = await ctx.newPage();
    await p.goto(base); await p.waitForSelector("#go");
    const views = [["home", null], ["note", ".note-item >> nth=0"], ["settings", "#open-settings, [href='#/settings']"]];
    for (const [name, sel] of views) {
      if (sel) { try { await p.click(sel, { timeout: 3000 }); await p.waitForTimeout(700); } catch { console.log(scheme, name, "skipped"); continue; } }
      const r = await p.evaluate((lumSrc) => {
        const lum = eval(lumSrc);
        const out = { unnamed: [], unlabeled: [], small: [], contrast: [], lang: document.documentElement.lang, h1: document.querySelectorAll("h1").length };
        const parse = (s) => (s.match(/[\d.]+/g) || []).map(Number);
        const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c.length >= 3 && (c[3] === undefined || c[3] > 0.9)) return c.slice(0, 3); } return [255, 255, 255]; };
        document.querySelectorAll("button,a[href],input,select,textarea,[role=tab],[role=menuitem]").forEach((el) => {
          const cs = getComputedStyle(el); if (cs.display === "none" || cs.visibility === "hidden" || el.closest("[hidden]") || el.type === "hidden") return;
          const name = (el.getAttribute("aria-label") || el.textContent || el.title || "").trim() || (el.labels && el.labels.length ? "x" : "") || el.placeholder;
          if (!name) out.unnamed.push(el.outerHTML.slice(0, 90));
          if (/input|select|textarea/i.test(el.tagName) && el.type !== "checkbox" && !(el.labels && el.labels.length) && !el.getAttribute("aria-label")) out.unlabeled.push(el.outerHTML.slice(0, 90));
          const r = el.getBoundingClientRect(); if (r.width && (r.height < 24 || r.width < 24) && !/checkbox|radio/.test(el.type || "")) out.small.push(`${el.tagName}.${el.className} ${Math.round(r.width)}x${Math.round(r.height)} "${(el.textContent || "").trim().slice(0, 20)}"`);
        });
        const seen = new Set();
        document.querySelectorAll("p,span,li,a,button,label,small,h1,h2,h3,td").forEach((el) => {
          if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) return;
          const cs = getComputedStyle(el); if (cs.display === "none" || cs.visibility === "hidden" || el.closest("[hidden]")) return;
          const fg = parse(cs.color).slice(0, 3), bg = bgOf(el);
          const L1 = lum(fg), L2 = lum(bg), ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
          const big = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && +cs.fontWeight >= 700);
          if (ratio < (big ? 3 : 4.5)) { const k = el.className + cs.color + ratio.toFixed(1); if (!seen.has(k)) { seen.add(k); out.contrast.push(`${ratio.toFixed(2)} ${el.tagName}.${el.className} "${el.textContent.trim().slice(0, 30)}"`); } }
        });
        return out;
      }, lumSrc);
      console.log(scheme, name, JSON.stringify(r, null, 1));
    }
    await ctx.close();
  }
  await b.close();
})().catch((e) => { console.error("FAILED", e); process.exit(1); });
