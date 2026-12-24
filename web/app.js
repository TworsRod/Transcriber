/* Live Transcriber: the window. Plain JavaScript, no downloads, works offline. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const S = {
  state: null, sessions: [], recordingId: null, started: 0, status: "", jobs: {},
  hits: null, query: "", module: "", N: null, typed: {}, target: {},
};

/* ---------- helpers */
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtTime = (s) => { s = Math.max(0, Math.floor(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + String(x).padStart(2, "0"); };
const fmtLen = (s) => { s = Math.round(s || 0); if (s < 60) return s ? s + " sec" : ""; const m = Math.round(s / 60); return m < 60 ? m + " min" : Math.floor(m / 60) + " h " + (m % 60 ? (m % 60) + " min" : ""); };
const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
function when(iso, long) {
  const d = new Date(iso), now = new Date();
  const days = Math.round((dayStart(now) - dayStart(d)) / 864e5);
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const day = days === 0 ? "Today" : days === 1 ? "Yesterday" : d.toLocaleDateString([], { day: "numeric", month: "short", year: days > 300 ? "numeric" : undefined });
  return long || days < 2 ? `${day}, ${t}` : day;
}
function groupOf(iso) {
  const days = Math.round((dayStart(new Date()) - dayStart(new Date(iso))) / 864e5);
  if (days <= 0) return "Today"; if (days === 1) return "Yesterday"; if (days < 7) return "This week";
  return new Date(iso).toLocaleDateString([], { month: "long", year: "numeric" });
}
const noteTitle = (m) => m.title || (m.module ? `${m.module}, ${when(m.created)}` : `Note, ${when(m.created)}`);

async function api(path, opts = {}) {
  const o = { method: opts.body !== undefined || opts.raw ? "POST" : "GET", ...opts };
  if (opts.raw) o.body = opts.body;  // a file, sent as it is
  else if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers = { "Content-Type": "application/json" }; }
  let r;
  try { r = await fetch(path, o); } catch (e) { throw new Error("Lost touch with the app. Close this window and open Live Transcriber again."); }
  let j = {};
  try { j = await r.json(); } catch (e) { /* downloads and empty replies */ }
  if (!r.ok) {
    if (j.needs && !opts._retried && await ensureExtra(j.needs)) return api(path, { ...opts, _retried: true });  // add-on downloaded, so try again
    throw new Error(j.error || `Something went wrong (${r.status}).`);
  }
  return j;
}
// Optional add-ons are downloaded the first time they're used. Resolves true once the add-on is ready.
async function ensureExtra(f) {
  const all = await api("/api/extras");
  const x = all[f];
  if (!x || x.installed) return !!x;
  if (!confirm(`${x.label} needs a small free download (about ${x.size}). It's kept inside the app only. Download it now?`)) return false;
  toast(`Downloading ${x.label.toLowerCase()}...`, "info", 4000);
  const done = new Promise((res) => { S.extraWait = res; });
  try { await api("/api/extras/install", { body: { feature: f } }); } catch (e) { S.extraWait = null; fail(e); return false; }
  return done;
}
function toast(text, level = "info", ms = 6000, action = null) {
  const el = document.createElement("div");
  el.className = "toast " + level; el.textContent = text;
  if (level === "error") el.setAttribute("role", "alert"); // read out straight away
  if (action) { const b = document.createElement("button"); b.type = "button"; b.className = "btn-text"; b.textContent = action.label; b.onclick = () => { el.remove(); action.run(); }; el.appendChild(b); }
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}
const fail = (e) => toast(e.message || String(e), "error", 9000);
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

function md(src) {
  const lines = esc(src || "").split("\n");
  const inline = (t) => t.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>");
  let out = "", stack = [], para = [];
  // one line stays one line (journal entries, typed points); the indent is kept so a credit still sits under its debit
  const flushPara = () => { if (para.length) { out += `<p>${para.map(inline).join("<br>")}</p>`; para = []; } };
  const closeTo = (n) => { while (stack.length > n) out += `</${stack.pop().tag}>`; };
  const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  const isSep = (l) => l !== undefined && l.includes("|") && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(l);
  const isNum = (c) => /^[\s$£€()+-]*(S\$)?[\d][\d,]*(\.\d+)?\s*%?\)?\s*$/.test(c);
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i], line = raw.replace(/\s+$/, "");
    let m;
    if (!line.trim()) { flushPara(); closeTo(0); continue; }
    if (line.includes("|") && isSep(lines[i + 1])) {  // a table: header row, a row of dashes, then the rows
      flushPara(); closeTo(0);
      const head = cells(line), align = cells(lines[i + 1]).map((c) => (/^:.*:$/.test(c) ? "center" : /:$/.test(c) ? "right" : ""));
      const rows = []; i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(cells(lines[i++]));
      i--;
      const td = (tag, c, k) => { const a = align[k] || (tag === "td" && isNum(c) ? "right" : ""); return `<${tag}${a ? ` class="${a}"` : ""}>${inline(c)}</${tag}>`; };
      out += `<div class="table-wrap"><table><thead><tr>${head.map((c, k) => td("th", c, k)).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${head.map((_, k) => td("td", r[k] || "", k)).join("")}</tr>`).join("")}</tbody></table></div>`;
      continue;
    }
    if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { flushPara(); closeTo(0); out += `<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`; continue; }
    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { flushPara(); closeTo(0); out += "<hr>"; continue; }
    if ((m = line.match(/^(\s*)([-*•]|\d+[.)])\s+(.*)$/))) {
      flushPara();
      const depth = Math.min(Math.floor(m[1].length / 2), 3) + 1, tag = /\d/.test(m[2]) ? "ol" : "ul";
      closeTo(depth);
      while (stack.length < depth) { out += `<${tag}>`; stack.push({ tag }); }
      const box = m[3].match(/^\[( |x|X)\]\s+(.*)$/);  // a to-do tick box
      out += `<li>${inline(box ? (box[1] === " " ? "\u2610 " : "\u2611 ") + box[2] : m[3])}</li>`; continue;
    }
    closeTo(0); para.push("&nbsp;".repeat(Math.min(raw.length - raw.trimStart().length, 12)) + line.trim());
  }
  flushPara(); closeTo(0);
  return out;
}

/* ---------- events from the app */
let es, opened = false;
function connect() {
  es = new EventSource("/api/events");
  es.onopen = () => {  // fires on every reconnect too (sleep and wake): catch up, but don't rebuild a note page, or the box you're typing in vanishes
    const first = !opened; opened = true;
    loadState().then(() => { loadSessions(); loadJobs(); loadDownloads(); if (first || !S.N) route(true); else reloadNote().then(paintAll); window.ltReady = true; });  // ltReady: see watchdog.js
  };
  es.onmessage = (e) => on(JSON.parse(e.data));
}
function on(m) {
  const N = S.N;
  switch (m.type) {
    case "status": S.status = m.text; paintLivebar(); break;
    case "level": { const l = $("#level"); if (l) l.style.width = Math.round(m.level * 100) + "%"; break; }
    case "recording":
      if (m.state === "on") {
        S.recordingId = m.id; S.started = m.started; S.status = "Listening..."; loadSessions(); paintPill(); if (N && N.id === m.id) { N.data.live = true; paintAll(); }
        rippleOn(false);  // the glow needs the graphics chip the speech model uses; this also covers a recording started from the phone or the tray
        if (!N && (location.hash || "#/") === "#/" && !(document.activeElement && document.activeElement.matches("input, textarea, select"))) homeView();
      }
      else if (m.state === "paused") { S.paused = true; S.pausedAt = m.elapsed; S.status = "Paused. Nothing is being recorded."; paintLivebar(); paintPill(); }
      else if (m.state === "resumed") { S.paused = false; S.started = m.started; S.status = "Listening..."; paintLivebar(); paintPill(); }
      else if (m.state === "stopping") { S.status = "Saving..."; paintLivebar(); }
      else if (m.state === "off") { S.recordingId = null; S.paused = false; S.target = {}; S.typed = {}; paintPill(); loadSessions(); if (N && N.id === m.id) { N.data.live = false; reloadNote().then(paintAll); } }
      else if (m.state === "error") { S.recordingId = null; S.starting = false; paintPill(); fail(new Error(m.text)); if (location.hash.startsWith("#/n/")) location.hash = "#/"; else route(true); }
      break;
    case "partial": capFeed(m.source, m.text, false); setTarget(m.source, m.text); break;
    case "segment":
      capFeed(m.segment.source, m.segment.text, true);
      if (N && N.data.live) {
        const segs = N.data.segments; segs.splice(m.index, 0, m.segment); delete S.target[m.segment.source]; delete S.typed[m.segment.source];
        if (!(N.tab === "transcript" && m.index === segs.length - 1 && segs.length > 1 && appendLine(m.index))) paintTranscript();
        else paintInterim();
      }
      break;
    case "speaker":
      if (N && N.data.live) {
        const g = N.data.segments.find((x) => x.source === m.source && Math.abs(x.t0 - m.t0) < 1e-6);
        if (g && !g.speaker) { g.speaker = m.speaker; if (N.tab === "transcript") debouncedPaintTranscript(); }
      }
      break;
    case "live_notes": if (N && N.id === m.id) { N.data.live_notes = m.text; paintNotes(); } break;
    case "notes_start": if (N && N.id === m.id) { N.data.notes = ""; N.streaming = true; N.tab = "notes"; paintAll(); } break;
    case "notes_delta": if (N && N.id === m.id) { N.data.notes += m.text; N.streaming = true; schedulePaintNotes(); } break;
    case "job": onJob(m); break;
    case "download": onDownload(m); break;
    case "sessions": loadSessions(); break;
    case "phone": { const el = $("#phone-state"); if (el) el.textContent = "Phone connected. Tap Start recording on the phone."; break; }
    case "slides": S.slideText = m.text; { const el = $("#slide-note"); if (el) el.textContent = m.text; } break;
    case "toast": toast(m.text, m.level === "error" ? "error" : "info"); break;
  }
}
// The download pop-up. Every download in the app (models, add-ons, updates) reports here, whatever page you are on.
S.downloads = {};
async function loadDownloads() { try { (await api("/api/downloads")).downloads.forEach((d) => { S.downloads[d.id] = d; }); paintDownloads(); } catch (e) { /* the pop-up just stays as it was */ } }
function onDownload(d) {
  S.downloads[d.id] = d; paintDownloads();
  if (d.state === "done") setTimeout(() => { if (S.downloads[d.id] && S.downloads[d.id].state === "done") { delete S.downloads[d.id]; paintDownloads(); } }, 4000);
}
function paintDownloads() {
  const el = $("#downloads"); if (!el) return;
  el.innerHTML = Object.values(S.downloads).map((d) => {
    const sized = d.size ? ` <span class="dl-size">${esc(/^about/.test(d.size) ? d.size : "about " + d.size)}</span>` : "";
    const head = d.state === "done" ? `${esc(cap1(d.label))} is ready` : d.state === "failed" ? `Couldn't download ${esc(d.label)}` : `Downloading ${esc(d.label)}`;
    const wait = d.state === "running" && d.pct == null;
    const bar = d.state === "running" ? `<div class="bar ${wait ? "wait" : ""}" role="progressbar" aria-valuemin="0" aria-valuemax="100" ${wait ? "" : `aria-valuenow="${d.pct}"`} aria-label="${esc(d.label)}"><i style="width:${wait ? 35 : d.pct}%"></i></div>` : "";
    const note = d.state === "failed" ? d.error : d.state === "done" ? "" : (d.pct != null ? `${d.pct}%${d.note ? " · " + d.note : ""}` : d.note || "Starting...");
    return `<div class="dl ${esc(d.state)}" ${d.state === "failed" ? 'role="alert"' : ""}><div class="dl-top"><strong>${head}</strong>${d.state === "running" ? sized : ""}</div>${bar}${note ? `<p class="dl-note">${esc(note)}</p>` : ""}${d.state === "failed" ? `<button class="btn-text" type="button" data-dl-x="${esc(d.id)}">Dismiss</button>` : ""}</div>`;
  }).join("");
}
const cap1 = (t) => t.charAt(0).toUpperCase() + t.slice(1);
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-dl-x]"); if (!b) return;
  delete S.downloads[b.dataset.dlX]; paintDownloads(); api(`/api/downloads/${encodeURIComponent(b.dataset.dlX)}/dismiss`, { body: {} }).catch(() => {});
});
const jobPct = (j) => (j.pct != null ? j.pct : (m => (m ? +m[1] : null))(/(\d+)%/.exec(j.message || "")));
const fmtLeft = (sec) => (sec == null ? "" : sec < 90 ? "about a minute left" : `about ${Math.round(sec / 60)} min left`);
const JOB_LABEL = { polish: "Improving the transcript", offline: "Getting ready for offline", notes: "Writing notes", translate: "Translating", speakers: "Labelling speakers", study: "Making revision material", recipe: "Running a saved prompt", separate: "Separating overlapping voices", import: "Transcribing", gpu: "Setting up the graphics card", extras: "Downloading an add-on", chapters: "Finding chapters", pull: "Downloading the AI model", repair: "Repairing", update: "Updating" };
async function loadJobs() { try { const r = await api("/api/jobs"); r.jobs.forEach((j) => { S.jobs[j.id] = j; }); paintRunning(); paintJobs(); } catch (e) { /* the list just stays as it was */ } }
function paintRunning() {
  const el = $("#running"); if (!el) return;
  const jobs = Object.values(S.jobs).filter((j) => !j.done && j.kind !== "backup" && j.kind !== "terms");
  el.hidden = !jobs.length;
  if (!jobs.length) { el.innerHTML = ""; return; }
  const title = (j) => { const m = S.sessions.find((x) => x.id === j.session); return m ? (m.title || m.module || "Note") : ""; };
  const pct = jobPct;
  el.innerHTML = `<h2>Running (${jobs.length})</h2>` + jobs.map((j) => {
    const p = pct(j), cancel = j.state === "queued" || j.kind === "import";
    const name = JOB_LABEL[j.kind] || "Working";
    const where = j.session ? `<a href="#/n/${encodeURIComponent(j.session)}">${esc(title(j) || "Open note")}</a>` : "";
    return `<div class="job"><div class="job-top"><strong>${esc(name)}</strong>${where}</div>
      <p class="job-msg">${esc(j.state === "queued" ? (j.message === "Starting..." ? "Waiting for its turn..." : j.message) : (j.message || "Working..."))}${p != null && j.eta != null ? esc(" · " + fmtLeft(j.eta)) : ""}</p>
      ${j.state === "queued" ? "" : `<div class="bar ${p == null ? "wait" : ""}" role="progressbar" aria-valuemin="0" aria-valuemax="100" ${p == null ? "" : `aria-valuenow="${p}"`} aria-label="${esc(name)}"><i style="width:${p == null ? 35 : p}%"></i></div>`}
      ${cancel ? `<button class="btn-text" data-cancel="${esc(j.id)}" type="button">Cancel</button>` : ""}</div>`;
  }).join("");
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-cancel]"); if (!b) return;
  b.disabled = true; api(`/api/jobs/${encodeURIComponent(b.dataset.cancel)}/cancel`, { body: {} }).catch((err) => { fail(err); b.disabled = false; });
});
function onJob(j) {
  S.jobs[j.id] = j;
  paintRunning();
  const N = S.N;
  if (N && j.session === N.id) {
    if (j.kind === "import" && !j.done) debouncedReload();
    paintJobs();
  }
  if (j.done) {
    if (j.error) fail(new Error(j.error));
    if (j.kind === "extras") { if (!j.error) toast(j.result, "info", 5000); if (S.extraWait) { S.extraWait(!j.error); S.extraWait = null; } }
    if (j.kind === "gpu") { if (!j.error) toast(j.result, "info", 12000); ["gpu-install", "gpu-remove"].forEach((i) => { const b = $("#" + i); if (b) b.disabled = false; }); if (S.onGpu) S.onGpu(); }
    if (j.kind === "offline") { if (!j.error) toast(j.result, "info", 8000); if (S.onOffline) S.onOffline(); }
    if (j.kind === "repair") { if (S.onRepair) S.onRepair(); if (!j.error) toast(j.result, "info", 12000); }
    if (j.kind === "update" && !j.error) { toast(j.result === "updated" ? "Updated. Press Restart now at the top to start using the new version." : "You already have the latest version.", "info", 12000); loadState(); }
    if (N && j.session === N.id) { N.streaming = false; reloadNote().then(paintAll); }
    if (j.kind === "pull" && !j.error) { toast(`${j.result} is ready and now used for notes.`, "info", 8000); loadState(); }
    if (j.kind === "backup" && !j.error) toast(`Backed up (${j.result} files copied).`, "info", 2500);
    if (j.kind === "recipe" && !j.error && S.onResults) S.onResults();
    if (j.kind === "terms") { if (location.hash === "#/modules") route(true); }
    setTimeout(() => { delete S.jobs[j.id]; paintJobs(); paintRunning(); }, 600);
    if (j.cancelled) toast("Stopped.", "info", 2500);
  }
}
const debouncedPaintTranscript = debounce(() => { if (!document.querySelector(".who-edit")) paintTranscript(); }, 600);
const debouncedReload = debounce(() => reloadNote().then(() => { paintTranscript(); paintTabs(); paintActions(); const dur = $("#dur"); if (dur && S.N) dur.textContent = fmtLen(S.N.data.meta.duration); }), 1500);

/* ---------- loading */
function applyDisplay(s) {
  const r = document.documentElement;
  r.dataset.text = s.ui_text || "normal"; if (s.ui_contrast) r.dataset.contrast = "high"; else delete r.dataset.contrast;
}
async function loadState() { S.state = await api("/api/state"); applyDisplay(S.state.settings); if (S.state.recovered.length) toast("A recording was cut short last time. The audio and text up to that point are saved in your notes.", "info", 12000); S.slideText = S.state.slide_status || ""; S.recordingId = S.state.recording; S.started = S.state.started || 0; S.paused = !!S.state.paused; S.pausedAt = S.state.elapsed; paintBanner(); paintPill(); }
async function loadSessions() {
  try { const r = await api("/api/sessions"); S.sessions = r.sessions; S.recordingId = r.recording; paintRail(); paintPill(); paintRunning(); } catch (e) { /* the rail just stays as it was */ }
}
async function reloadNote() {
  if (!S.N) return;
  const keep = S.N;
  try { const d = await api("/api/session/" + encodeURIComponent(keep.id)); if (S.N === keep) keep.data = d; } catch (e) { /* ignore */ }
}

/* ---------- rail, banner, recording pill */
function paintModuleFilter() {
  const sel = $("#mod-filter"), mods = [...new Set(S.sessions.map((m) => m.module).filter(Boolean))].sort();
  if (S.module && !mods.includes(S.module)) S.module = "";  // the last note in that module was moved or deleted
  sel.hidden = !mods.length;
  sel.innerHTML = `<option value="">All modules</option>` + mods.map((m) => `<option value="${esc(m)}" ${m === S.module ? "selected" : ""}>${esc(m)}</option>`).join("");
}
function paintRail() {
  paintModuleFilter();
  const list = $("#note-list");
  const cur = (location.hash.match(/^#\/n\/([^/@]+)/) || [])[1];
  if (S.hits) {
    const hits = S.hits.filter((h) => !S.module || h.module === S.module);
    list.innerHTML = hits.length ? hits.map((h) => `<a class="note-item" href="#/n/${encodeURIComponent(h.id)}${h.t0 != null ? "@" + h.t0 : ""}"><span class="t">${esc(h.title || h.module || "Note")}</span><span class="m">${h.created ? esc(when(h.created)) : ""}${h.t0 != null ? " · " + fmtTime(h.t0) : ""}</span><span class="hit-text">${esc(h.text)}</span></a>`).join("")
      : `<p class="empty-list">Nothing matches "${esc(S.query)}".</p>`;
    return;
  }
  const q = S.query.toLowerCase();
  const items = S.sessions.filter((m) => (!S.module || m.module === S.module) && (!q || `${m.title} ${m.module} ${m.preview}`.toLowerCase().includes(q)));
  if (!items.length) { list.innerHTML = `<p class="empty-list">${q ? "No notes match that." : "Your notes will show up here."}</p>`; return; }
  let html = "", last = "";
  for (const m of items) {
    const g = groupOf(m.created);
    if (g !== last) { html += `<div class="group-title">${esc(g)}</div>`; last = g; }
    const live = m.id === S.recordingId;
    const meta = live ? `<span class="live">Recording now</span>` : esc([when(m.created).replace(/^(Today|Yesterday), /, ""), fmtLen(m.duration), m.module].filter(Boolean).join(" · "));
    html += `<a class="note-item" href="#/n/${encodeURIComponent(m.id)}" ${m.id === cur ? 'aria-current="page"' : ""}><span class="t">${esc(noteTitle(m))}</span><span class="m">${meta}</span></a>`;
  }
  list.innerHTML = html;
}
function paintBanner() {
  const u = S.state && S.state.update;
  if (S.state && S.state.running_version !== S.state.version) {  // new files are on disk, but the old program is still running
    $("#banner").innerHTML = `<div class="banner"><span>Updated to version ${esc(S.state.version)}. Restart to start using it.</span><button class="btn btn-primary" id="restart" type="button">Restart now</button></div>`;
    $("#restart").onclick = restartApp; return;
  }
  $("#banner").innerHTML = u ? `<div class="banner"><span>Version ${esc(u)} is ready.</span><button class="btn btn-primary" id="upd" type="button">Update now</button></div>` : "";
  const b = $("#upd"); if (b) b.onclick = applyUpdate;
}
function paintPill() {
  const el = $("#rec-pill"), id = S.recordingId;
  document.title = id ? (S.paused ? "⏸ Paused - Live Transcriber" : "● Recording - Live Transcriber") : "Live Transcriber";
  const here = location.hash.split("@")[0] === "#/n/" + id;
  if (!id || here) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  el.innerHTML = `<a class="rec-link" href="#/n/${encodeURIComponent(id)}"><span class="dot ${S.paused ? "" : "pulse"}"></span>${S.paused ? "Paused" : "Recording"}, back to note</a>`;
}
async function restartApp() {
  let oldPid = null;
  try { oldPid = (await (await fetch("/api/ping", { cache: "no-store" })).json()).pid; } catch (e) { /* fine */ }
  try { await api("/api/restart", { body: {} }); } catch (e) { fail(e); return; }
  document.body.innerHTML = `<p id="rs" style="padding:40px;font:16px system-ui">Restarting Live Transcriber. This page comes back by itself in a few seconds.</p>`;
  const t0 = Date.now();
  await new Promise((r) => setTimeout(r, 2500));  // let the old program finish quitting first
  for (;;) {
    try { const r = await fetch("/api/ping", { cache: "no-store" }); if (r.ok && (await r.json()).pid !== oldPid) { location.reload(); return; } } catch (e) { /* not back yet */ }
    if (Date.now() - t0 > 90000) { document.getElementById("rs").textContent = "It didn't come back. Close this window, then open start_mac.command (Mac) or start_windows.bat (Windows) again."; return; }
    await new Promise((r) => setTimeout(r, 1000));
  }
}
async function applyUpdate() {
  try { await api("/api/update/apply", { body: {} }); toast("Updating..."); } catch (e) { fail(e); }
}

/* ---------- router */
window.addEventListener("hashchange", () => { document.body.classList.remove("nav-open"); route(); });
function route(force) {
  const h = location.hash || "#/";
  let m;
  if (h !== "#/" && h !== "#") rippleOn(false);
  S.N = h.startsWith("#/n/") ? S.N : null;
  document.querySelectorAll(".rail-foot a").forEach((a) => a.toggleAttribute("aria-current", a.getAttribute("href") === h.split("?")[0]));
  if ((m = h.match(/^#\/n\/([^/@]+)(?:@([\d.]+))?/))) return openNote(decodeURIComponent(m[1]), force, m[2] ? parseFloat(m[2]) : null);
  if (h === "#/settings") return settingsView();
  if (h === "#/modules") return modulesView();
  if (h === "#/ask") return askView();
  homeView();
  paintRail(); paintPill();
}

/* ---------- home */
// The animated background lives on the Home screen only, and never while recording (the speech model needs the graphics chip).
function rippleOn(on) {
  const body = document.body;
  if (!on || (S.state && S.state.settings.home_ripple === false)) { if (window.Ripple) Ripple.stop(); body.classList.remove("home"); return; }
  const go = () => { body.classList.add("home"); if (!Ripple.start($("#ripple"))) body.classList.remove("home"); };   // shown first: it needs a size to draw into
  if (window.Ripple) return go();
  if (S.rippleLoading) return;
  S.rippleLoading = true;
  const el = document.createElement("script"); el.src = "/ripple.js";
  el.onload = () => { S.rippleLoading = false; if (location.hash === "" || location.hash === "#/") go(); };
  el.onerror = () => { S.rippleLoading = false; };   // can't load it: the page just stays plain dark
  document.head.appendChild(el);
}
function homeView() {
  if (!S.lastWarm || Date.now() - S.lastWarm > 600000) { S.lastWarm = Date.now(); api("/api/warmup", { body: {} }).catch(() => {}); }  // load the models in the background so Record starts at once
  const st = S.state || { settings: {} };
  const s = st.settings;
  const rec = !!S.recordingId;
  rippleOn(!rec);
  view.innerHTML = `<div class="page"><section class="hero">
    <h1>Record a lecture or meeting.</h1>
    <p>It types as it listens and writes your notes when you stop. Everything stays on this computer.</p>
    ${rec ? `<a class="btn btn-primary" href="#/n/${encodeURIComponent(S.recordingId)}">Go to the recording</a>` : `
    <button class="rec-big" id="go" type="button"><span class="disc"></span><span id="go-label">Start recording</span></button>
    <p class="source-line" id="src-line"></p>
    <div class="source-panel" id="src-panel" hidden>
      <label class="check"><input type="checkbox" id="use-mic"><span>Microphone<small>For lectures and seminars in the room.</small></span></label>
      <label class="check"><input type="checkbox" id="use-comp"><span>Computer audio<small>For Zoom, Teams and videos. <span id="comp-note"></span></small></span></label>
      <div class="field" id="comp-pick" hidden><label for="comp-src">Record the computer's sound from</label><select id="comp-src"></select></div>
      <label class="check"><input type="checkbox" id="use-slides"><span>Capture the lesson's slides<small>Saves a picture of the Zoom or Teams window when the slide changes. Only that window, never your screen.</small></span></label>
      <div class="field"><label for="tpl">Note style</label><select id="tpl">${Object.entries(st.templates || {}).map(([k, v]) => `<option value="${k}" ${k === (s.template || "lecture") ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
      <div class="field"><label for="module">Module (optional)</label><input id="module" type="text" list="modules-list" placeholder="e.g. ACC201" autocomplete="off"><datalist id="modules-list">${(st.modules || []).map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
      <span class="hint">Lets the app use that module's slides to spell things right.</span></div>
    </div>`}
    <div id="whatsnew"></div><div id="onboard"></div>
    <p class="hint" style="margin-top:14px">Only record where it's allowed, and tell people on calls.</p>
    <details class="other-ways" id="other-ways"><summary>Other ways to add a recording</summary>
    <p class="add-file">Already have a recording? <label class="btn-text" style="cursor:pointer">Add a recording<input type="file" id="f-audio" hidden accept="audio/*,video/*,.mp3,.m4a,.wav,.mp4,.mov,.mkv,.webm"></label>
      or <label class="btn-text" style="cursor:pointer">add a transcript<input type="file" id="f-text" hidden accept=".txt,.md,.docx,.pdf"></label></p>
    <p class="add-file">Want to use your phone as the microphone? <button class="btn-text" id="phone-open" type="button">Use my phone as a mic</button></p>
    <div id="phone-panel" aria-live="polite"></div>
    <form class="yt-form" id="yt-form"><label for="yt-url">Or paste a YouTube lecture link</label><div class="yt-row"><input id="yt-url" type="url" placeholder="https://www.youtube.com/watch?v=..." autocomplete="off"><button class="btn" id="yt-go" type="submit">Get transcript</button></div>
      <span class="hint">Only the audio is downloaded. It's transcribed on this computer.</span></form>
    </details>
  </section></div>`;
  if (rec) return;
  const mic = $("#use-mic"), comp = $("#use-comp"), mod = $("#module");
  $("#use-slides").onchange = (e) => { if (e.target.checked) ensureExtra("slides").then((ok) => { if (!ok) e.target.checked = false; }); };
  $("#use-slides").checked = !!s.capture_slides; mic.checked = s.use_mic !== false; comp.checked = !!s.use_computer; mod.value = s.module || "";
  const line = () => {
    const parts = [mic.checked && "your microphone", comp.checked && "computer audio"].filter(Boolean);
    $("#src-line").innerHTML = `Will listen to ${parts.length ? parts.join(" and ") : "nothing yet"}${mod.value ? ` for ${esc(mod.value)}` : ""}. <button class="btn-text" id="chg" type="button" aria-expanded="${!$("#src-panel").hidden}">Change</button>`;
    $("#chg").onclick = () => { const p = $("#src-panel"); p.hidden = !p.hidden; line(); };
  };
  [mic, comp, mod].forEach((el) => el.addEventListener("input", line)); line();
  api("/api/devices").then((d) => {
    if (!d.computer.length) { $("#comp-note").textContent = S.state.platform === "darwin" ? "A Mac needs macOS 14.2 or later, or BlackHole. After installing BlackHole, quit and reopen this app. See Settings, Updates & help." : "None found."; if (!d.computer.length) { comp.checked = false; comp.disabled = true; line(); } }
    const own = (l) => l.startsWith("Mac sound"); // the Mac's own sound (lt/mactap.py), offered beside BlackHole or alone
    if (d.computer.length > 1 && d.computer.some(own)) {
      $("#comp-src").innerHTML = d.computer.map((l) => `<option value="${esc(l)}" ${l === s.computer_source ? "selected" : ""}>${esc(own(l) ? "Mac sound (new, test it first)" : l.replace(/ \(computer audio\)$/, ""))}</option>`).join("");
      $("#comp-pick").hidden = false;
    } else if (d.computer.some(own)) $("#comp-note").textContent = "New on a Mac: test it before you rely on it.";
    if (!d.mics.length) { mic.disabled = true; mic.checked = false; if (d.computer.length) comp.checked = true; line(); }
  }).catch(fail);
  $("#go").onclick = async () => {
    const b = $("#go"); b.disabled = true; $("#go-label").textContent = "Getting ready...";
    try {
      const r = await api("/api/record/start", { body: { mic: mic.checked, computer: comp.checked, computer_source: $("#comp-src").value, module: mod.value.trim(), template: $("#tpl").value, slides: $("#use-slides").checked } });
      S.recordingId = r.id; S.status = S.status || "Getting ready..."; location.hash = "#/n/" + encodeURIComponent(r.id);
    } catch (e) { fail(e); b.disabled = false; $("#go-label").textContent = "Start recording"; }
  };
  if (!s.onboarded) onboarding();
  else if ((S.state.whats_new || []).length) {
    $("#whatsnew").innerHTML = `<section class="onboard" aria-label="What's new"><h2>What's new in ${esc(S.state.running_version)}</h2>${S.state.whats_new.map((r) => `<p><strong>${esc(r.v)}</strong></p><ul>${r.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`).join("")}
      <div class="row"><button class="btn" id="wn-done" type="button">Got it</button></div></section>`;
    $("#wn-done").onclick = () => api("/api/settings", { body: { seen_version: S.state.running_version } }).then((r) => { S.state.settings = r.settings; S.state.whats_new = []; $("#whatsnew").innerHTML = ""; }).catch(fail);
  }
  $("#phone-open").onclick = async () => {
    const box = $("#phone-panel"); box.innerHTML = `<p class="hint">Getting ready...</p>`;
    try {
      const r = await api("/api/phone/start", { body: {} });
      box.innerHTML = `<section class="section phone-box"><h2>Use your phone as the microphone</h2>
        <div class="qr" role="img" aria-label="QR code for the phone link">${r.qr || ""}</div>
        <ol class="steps"><li>Connect your phone to the same Wi-Fi as this computer.</li>
        <li>Open the phone's Camera, point it at the code and tap the link.</li>
        <li>Your phone will say the connection isn't private. That's because this app made its own certificate, on this computer. In Safari tap <strong>Show Details</strong>, then <strong>visit this website</strong>, then <strong>Visit Website</strong>.</li>
        <li>Allow the microphone and tap <strong>Start recording</strong>. The words show up here and on the phone.</li></ol>
        <p class="hint" id="phone-state">Waiting for your phone...</p>
        <details><summary>No camera? Type the link instead</summary><p class="link-text">${esc(r.url)}</p></details>
        <div class="row"><button class="btn" id="phone-stop" type="button">Stop sharing</button></div></section>`;
      box.scrollIntoView({ block: "center" });
      $("#phone-stop").onclick = () => api("/api/phone/stop", { body: {} }).then(() => { box.innerHTML = ""; toast("Phone sharing is off.", "info", 2500); }).catch(fail);
    } catch (e) { box.innerHTML = ""; fail(e); }
  };
  $("#yt-form").onsubmit = async (e) => {
    e.preventDefault();
    const url = $("#yt-url").value.trim();
    if (!url) { toast("Paste a YouTube link first."); return; }
    $("#yt-go").disabled = true;
    try { const r = await api("/api/import-url", { body: { url } }); location.hash = "#/n/" + encodeURIComponent(r.id); }
    catch (err) { fail(err); $("#yt-go").disabled = false; }
  };
  $("#f-audio").onchange = (e) => addFile(e.target.files[0], "audio");
  $("#f-text").onchange = (e) => addFile(e.target.files[0], "text");
}
async function onboarding() {
  const el = $("#onboard"); if (!el) return;
  let h; try { h = await api("/api/health"); } catch (e) { return; }
  const rows = [
    [h.mics > 0, "Microphone", h.mics > 0 ? "Found." : "None found. Plug one in or allow microphone access."],
    [h.ai === "ok", "Notes AI", h.ai === "ok" ? `Ready (${h.model}).` : h.ai === "down" ? "Ollama isn't running. Install it from ollama.com, open it, then come back. Recordings still work without it." : `Ollama is running, but ${h.model} isn't downloaded. Pick one in Settings > Notes & AI.`],
    [true, "Speech model", "Downloads by itself the first time you record, so the first start takes a few minutes."],
  ];
  const hide = () => { $("#ob-done").onclick = () => api("/api/settings", { body: { onboarded: true, seen_version: S.state.running_version } }).then((r) => { S.state.settings = r.settings; el.innerHTML = ""; }).catch(fail); };
  if (rows.every((r) => r[0])) {  // nothing to fix: one calm line instead of a checklist
    el.innerHTML = `<p class="onboard-ok">All set: microphone and notes AI are ready (${esc(h.model)}). The speech model downloads the first time you record. <button class="btn-text" id="ob-done" type="button">Hide this</button></p>`;
    hide();
    return;
  }
  el.innerHTML = `<section class="onboard" aria-label="Getting ready"><h2>Getting ready</h2><ul>${rows.map(([ok, n, t]) => `<li><strong>${n}:</strong> ${ok ? "OK" : "Needs attention"}. ${esc(t)}</li>`).join("")}</ul>
    <div class="row"><a class="btn" href="#/settings">Open Settings</a><button class="btn-text" id="ob-done" type="button">Got it, hide this</button></div></section>`;
  hide();
}
async function addFile(file, kind) {
  if (!file) return;
  toast(`Adding ${file.name}...`);
  try {
    const r = await api(`/api/import?kind=${kind}&name=${encodeURIComponent(file.name)}&module=${encodeURIComponent((S.state.settings.module || ""))}`, { raw: true, method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
    location.hash = "#/n/" + encodeURIComponent(r.id);
  } catch (e) { fail(e); }
}

/* ---------- drop a file anywhere in the window */
const isFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
window.addEventListener("dragover", (e) => { if (isFiles(e)) { e.preventDefault(); document.body.classList.add("dragging"); } });
window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("dragging"); });
window.addEventListener("drop", async (e) => {
  document.body.classList.remove("dragging");
  if (!isFiles(e) || e.target.closest(".drop")) return;  // the Modules page has its own drop areas
  e.preventDefault();
  for (const f of e.dataTransfer.files) {
    if (/\.(mp3|m4a|wav|mp4|mov|mkv|webm|aac|flac|ogg)$/i.test(f.name)) await addFile(f, "audio");
    else if (/\.(txt|md|docx)$/i.test(f.name)) await addFile(f, "text");
    else if (/\.(pptx|pdf)$/i.test(f.name)) {
      const mod = (S.state.settings.module || "").trim();
      if (!mod) { toast("To add slides, pick a module on Home first, then drop the file again.", "error", 8000); continue; }
      try { const r = await api(`/api/modules/${encodeURIComponent(mod)}/files?name=${encodeURIComponent(f.name)}`, { raw: true, method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f }); toast(`Added ${f.name} to ${mod}. Found ${r.new_terms.length} new terms.`, "info", 6000); } catch (err) { fail(err); }
    } else toast(`${f.name} isn't a file type I can use. Try audio, video, PDF, PowerPoint, Word or text.`, "error", 7000);
  }
});

/* ---------- a note */
async function openNote(id, force, jump) {
  if (S.N && S.N.id === id && !force) { paintRail(); paintPill(); if (jump != null) doJump(jump); return; }
  let d;
  try { d = await api("/api/session/" + encodeURIComponent(id)); } catch (e) { fail(e); location.hash = "#/"; return; }
  const live = d.live;
  S.N = { id, data: d, tab: live ? "transcript" : (d.notes.trim() || d.writing_notes ? "notes" : "transcript"), editing: false, panel: null, menu: null, streaming: d.writing_notes, answer: null, trTab: null, trText: "" };
  const t = d.meta;
  view.innerHTML = `<div class="page" id="note-page">
    <div id="livebar"></div>
    <header class="note-head">
      <h1 class="sr">Note</h1><label class="sr" for="title">Title</label>
      <input class="title-input" id="title" type="text" placeholder="${esc(noteTitle(t))}" value="${esc(t.title || "")}" autocomplete="off">
      <div class="note-meta"><span>${esc(when(t.created, true))}</span><span id="dur"></span>
        <label class="sr" for="mod">Module</label><input id="mod" type="text" list="mods2" placeholder="Add a module" value="${esc(t.module || "")}" autocomplete="off"><datalist id="mods2">${(S.state.modules || []).map((m) => `<option value="${esc(m)}">`).join("")}</datalist></div>
    </header>
    <div class="note-bar"><div class="tabs" role="tablist" id="tabs"></div><div class="actions" id="actions"></div></div>
    <div id="chapters"></div><div id="jobs"></div><div id="panel"></div>
    <div id="body"></div>
    <div class="ask-dock" id="ask-dock"></div>
  </div><div id="player"></div>`;
  $("#title").onchange = (e) => saveMeta({ title: e.target.value });
  $("#mod").onchange = async (e) => { await saveMeta({ module: e.target.value }); if (S.N && S.N.data.live) api("/api/record/module", { body: { module: e.target.value } }).catch(() => {}); };
  paintAll(); paintRail(); paintPill();
  if (jump != null) doJump(jump);
}
function doJump(t) {  // from a search result: show that line and cue the audio there
  const N = S.N; if (!N) return;
  N.tab = "transcript"; paintTabs(); paintActions(); paintBody(); finishLines();
  const segs = N.data.segments; let idx = 0;
  for (let i = 0; i < segs.length; i++) { if (segs[i].t0 <= t + 0.2) idx = i; else break; }
  const l = $("#ln" + idx); if (l) { l.scrollIntoView({ block: "center" }); l.classList.add("playing"); }
  const a = $("#aud"); if (a) { a.addEventListener("loadedmetadata", () => { a.currentTime = t; }, { once: true }); if (a.readyState > 0) a.currentTime = t; }
}
async function saveMeta(b) {
  try { await api(`/api/session/${encodeURIComponent(S.N.id)}/meta`, { body: b }); Object.assign(S.N.data.meta, b); loadSessions(); } catch (e) { fail(e); }
}
function paintChapters() {
  const el = $("#chapters"), N = S.N; if (!el || !N) return;
  const d = N.data, ch = d.chapters || [];
  if (d.live || !d.segments.length) { el.innerHTML = ""; return; }
  if (!ch.length) { el.innerHTML = d.meta.duration > 180 ? `<p class="chap-none"><button class="btn-text" id="mk-ch" type="button">Find chapters</button><span class="hint">Splits this into sections you can jump between.</span></p>` : ""; const b = $("#mk-ch"); if (b) b.onclick = () => { b.disabled = true; api(`/api/session/${encodeURIComponent(N.id)}/chapters`, { body: {} }).catch((e) => { fail(e); b.disabled = false; }); }; return; }
  el.innerHTML = `<details class="chapters"><summary>Chapters (${ch.length})</summary><ol>${ch.map((c) => `<li><a href="#/n/${encodeURIComponent(N.id)}@${c.t}"><span class="ct">${fmtTime(c.t)}</span> ${esc(c.title)}</a></li>`).join("")}</ol></details>`;
}
function paintAll() {
  if (!S.N) return;
  paintLivebar(); paintTabs(); paintActions(); paintChapters(); paintJobs(); paintPanel(); paintBody(); paintDock(); paintPlayer(); paintPill();
  const d = S.N.data; const dur = $("#dur"); if (dur) dur.textContent = fmtLen(d.meta.duration);
}
function paintSlides() {
  const N = S.N, el = $("#tab-body"), d = N.data, sl = d.slides || [];
  const said = (i) => { const t0 = sl[i].t, t1 = i + 1 < sl.length ? sl[i + 1].t : Infinity; return d.segments.filter((g) => g.t0 >= t0 - 0.5 && g.t0 < t1).map((g) => g.text).join(" "); };
  el.innerHTML = `<div class="slides">${sl.map((x, i) => `<figure class="slide"><a href="#/n/${encodeURIComponent(N.id)}@${x.t}" class="slide-t">${fmtTime(x.t)}</a>
    <img loading="lazy" src="/api/session/${encodeURIComponent(N.id)}/slide/${encodeURIComponent(x.file)}" alt="Slide at ${fmtTime(x.t)}"><figcaption>${esc(said(i)) || "<span class=\"hint\">Nothing was said during this slide.</span>"}</figcaption></figure>`).join("")}</div>`;
}
function paintBody() {
  const N = S.N; if (!N) return;
  if (N.tab === "notes" && !N.streaming) {  // a job finishing must not wipe the words being typed
    if (N.editing && $("#ed")) return;
    if (N.data.live && !N.data.notes.trim() && $("#mine")) { paintNotes(); return; }
  }
  $("#body").innerHTML = `<div id="tab-body" role="tabpanel"></div>`; if (N.tab === "transcript") paintTranscript(); else if (N.tab === "slides") paintSlides(); else paintNotes(); }
function paintLivebar() {
  const N = S.N, el = $("#livebar"); if (!el) return;
  if (!N || !N.data.live) { el.innerHTML = ""; return; }
  const starting = !S.started, recap = ($("#recap-out") || {}).innerHTML || "";  // a "What did I miss?" answer stays when the bar repaints
  el.innerHTML = `<div class="livebar ${S.paused ? "paused" : ""}"><span class="dot ${S.paused ? "" : "pulse"}"></span><span class="timer" id="timer">${starting ? "" : fmtTime(S.paused ? S.pausedAt : Date.now() / 1000 - S.started)}</span>${S.paused ? `<strong class="paused-tag">Paused</strong>` : ""}<span class="meter" title="Sound level" aria-hidden="true"><i id="level"></i></span><span class="live-actions"><button class="btn" id="pause" type="button" title="Stop listening for a bit, then carry on in the same note (Alt+P)">${S.paused ? "Resume" : "Pause"}</button><button class="btn" id="flag" type="button">Flag this</button><details class="live-more"><summary class="btn">More</summary><div class="menu" role="menu"><button role="menuitem" id="caps" type="button" title="Tiny captions that stay on top of other windows (Alt+C)">Captions</button><button role="menuitem" id="recap" type="button">What did I miss?</button></div></details><button class="btn btn-primary" id="stop" type="button">Stop</button></span><span class="status" id="status" aria-live="polite">${esc(S.status || "")}</span><span class="slide-note" id="slide-note">${esc(S.slideText || "")}</span></div><div id="recap-out" aria-live="polite">${recap}</div>`;
  $("#pause").onclick = togglePause;
  $("#flag").onclick = flagNow;
  const closeMore = () => { $(".live-more").open = false; };
  $("#caps").onclick = () => { closeMore(); toggleCaptions(); };
  const showRecap = (html) => { const o = $("#recap-out"); if (o) o.innerHTML = html; };  // looked up each time: the bar may have repainted while the AI was thinking
  $("#recap").onclick = async () => { closeMore(); showRecap(`<div class="answer"><span class="caret">Catching up</span></div>`);
    try { const r = await api(`/api/session/${encodeURIComponent(N.id)}/recap`, { body: {} }); showRecap(`<div class="answer">${md(r.text)}</div>`); } catch (e) { showRecap(""); fail(e); } };
  $("#stop").onclick = async () => { $("#stop").disabled = true; try { await api("/api/record/stop", { body: {} }); } catch (e) { fail(e); $("#stop").disabled = false; } };
}
async function deleteNote() {
  const id = S.N.id;
  try {
    const r = await api(`/api/session/${encodeURIComponent(id)}/delete`, { body: {} });
    location.hash = "#/"; loadSessions();
    toast("Note deleted. It stays in the Recycle Bin or Trash too.", "info", 12000, { label: "Undo", run: async () => {
      try { await api("/api/undo-delete", { body: { id: r.undo } }); toast("Brought back.", "info", 2500); await loadSessions(); location.hash = "#/n/" + encodeURIComponent(r.undo); } catch (e) { fail(e); }
    } });
  } catch (e) { fail(e); }
}
/* ---------- mini caption bar: a small window that stays on top of Zoom, Teams and videos while you record */
const CAP = { win: null, box: null, lines: [], partial: {} };
function capPaint() {
  if (!CAP.box) return;
  const live = Object.values(CAP.partial).filter(Boolean).join(" ");
  CAP.box.textContent = (CAP.lines.slice(-2).join(" ") + " " + live).trim().split(/\s+/).slice(-32).join(" ") || "Listening...";
}
function capFeed(source, text, final) {
  if (!CAP.win) return;
  if (final) { CAP.lines.push(text); delete CAP.partial[source]; if (CAP.lines.length > 6) CAP.lines.shift(); } else CAP.partial[source] = text;
  capPaint();
}
async function toggleCaptions() {
  if (CAP.win) { CAP.win.close(); return; }
  let w = null, onTop = false;
  try { if (window.documentPictureInPicture) { w = await documentPictureInPicture.requestWindow({ width: 560, height: 130 }); onTop = true; } } catch (e) { w = null; }
  if (!w) w = window.open("", "lt-captions", "popup=yes,width=560,height=130");
  if (!w) { toast("Your browser blocked the caption window. Allow pop-ups for this page and try again.", "error"); return; }
  const d = w.document; d.title = "Captions";
  d.body.style.cssText = "margin:0;background:#111;color:#fff;font:600 24px/1.35 system-ui,sans-serif;padding:12px 16px;overflow:hidden";
  const box = d.createElement("div"); box.setAttribute("aria-live", "polite"); d.body.appendChild(box);
  CAP.win = w; CAP.box = box; CAP.lines = []; CAP.partial = {};
  w.addEventListener("pagehide", () => { CAP.win = null; CAP.box = null; });
  w.addEventListener("keydown", (e) => { if (e.key === "Escape") w.close(); });
  capPaint();
  if (!onTop) toast("This browser can't keep the captions on top. Chrome or Edge can. You can still drag this window next to your lesson.", "info", 9000);
}
async function togglePause() { try { await api(S.paused ? "/api/record/resume" : "/api/record/pause", { body: {} }); } catch (e) { fail(e); } }
async function flagNow() { try { const r = await api("/api/record/flag", { body: {} }); if (S.N) (S.N.data.flags = S.N.data.flags || []).push(r.t); toast("Flagged. It will be starred in your notes.", "info", 1800); paintTranscript(); } catch (e) { fail(e); } }
setInterval(() => { const t = $("#timer"); if (t && S.started && !S.paused) t.textContent = fmtTime(Date.now() / 1000 - S.started); }, 1000);

function paintTabs() {
  const N = S.N, d = N.data;
  const tabs = [["notes", "Notes"], ["transcript", "Transcript"], ...(d.slides && d.slides.length ? [["slides", `Slides (${d.slides.length})`]] : []), ...d.translations.map((t) => ["tr:" + t.id, t.language])];
  $("#tabs").innerHTML = tabs.map(([id, label]) => `<button class="tab" role="tab" type="button" data-t="${esc(id)}" aria-selected="${N.tab === id}">${esc(label)}</button>`).join("");
  document.querySelectorAll("#tabs .tab").forEach((b) => b.onclick = () => selectTab(b.dataset.t));
}
async function selectTab(t) {
  const N = S.N; N.tab = t; N.editing = false;
  if (t.startsWith("tr:")) { try { N.trText = (await api(`/api/session/${encodeURIComponent(N.id)}/translation/${t.slice(3)}`)).text; } catch (e) { fail(e); } }
  paintTabs(); paintActions(); paintBody();
}
function paintActions() {
  const N = S.N, d = N.data, el = $("#actions");
  const hasText = d.segments.length > 0, live = d.live;
  let h = "";
  if (!live && hasText && !d.notes.trim()) h += `<div class="grp"><label class="grp-label" for="tpl">Style</label><select id="tpl" class="btn">${Object.entries(S.state.templates).map(([k, v]) => `<option value="${k}" ${k === (d.meta.template || S.state.settings.template) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
    <button class="btn btn-primary" id="mk" type="button" ${N.streaming ? "disabled" : ""}>Write notes</button></div>`;
  h += `<div class="grp grp-end">`;
  if (N.tab === "notes" && d.notes.trim() && !live) h += `<button class="btn" id="edit" type="button">${N.editing ? "Done" : "Edit"}</button>`;
  if (!live && hasText) h += `<button class="btn" id="share" type="button" aria-haspopup="true" aria-expanded="${N.menu === "share"}">Share</button>`;
  if (!live) h += `<button class="btn" id="more" type="button" aria-haspopup="true" aria-expanded="${N.menu === "more"}">More</button>`;
  h += `</div>` + menuHtml();
  el.innerHTML = h;
  if ($("#tpl")) $("#tpl").onchange = (e) => { saveMeta({ template: e.target.value }); toast("Next time you press Write notes, it uses this style.", "info", 2500); };
  if ($("#mk")) $("#mk").onclick = () => api(`/api/session/${encodeURIComponent(N.id)}/make-notes`, { body: {} }).catch(fail);
  if ($("#edit")) $("#edit").onclick = toggleEdit;
  if ($("#share")) $("#share").onclick = (e) => { e.stopPropagation(); N.menu = N.menu === "share" ? null : "share"; paintActions(); };
  if ($("#more")) $("#more").onclick = (e) => { e.stopPropagation(); N.menu = N.menu === "more" ? null : "more"; paintActions(); };
  bindMenu();
}
function menuHtml() {
  const N = S.N, d = N.data; if (!N.menu) return "";
  const id = encodeURIComponent(N.id);
  if (N.menu === "share") return `<div class="menu" role="menu" id="menu">
    <a role="menuitem" data-ex="docx" href="#">Word document</a><a role="menuitem" data-ex="pdf" href="#">PDF</a><a role="menuitem" data-ex="pptx" href="#">Slides (PowerPoint)</a><a role="menuitem" data-ex="md" href="#">Markdown (for Notion)</a>
    <button role="menuitem" id="ics" type="button">Deadlines to calendar (.ics)</button>
    <hr><button role="menuitem" id="copy" type="button">Copy notes</button>
    <hr><label class="check" style="padding:6px 10px"><input type="checkbox" id="inc" ${N.noTranscript ? "" : "checked"}><span>Include the transcript</span></label></div>`;
  const item = (p, label) => `<button role="menuitem" data-p="${p}" type="button">${label}</button>`;
  const grp = (title, items) => { const h = items.filter(Boolean).join(""); return h ? `<div class="menu-h" aria-hidden="true">${title}</div>${h}` : ""; };
  const text = d.segments.length > 0;
  return `<div class="menu" role="menu" id="menu">
    ${grp("Study", [text && item("study", "Flashcards and questions"), text && item("recipe", "Run a saved prompt"), text && item("factcheck", "Check against slides")])}
    ${grp("Transcript", [item("translate", "Translate"), d.has_audio && item("polish", "Improve transcript"), d.has_audio && item("speakers", "Label speakers")])}
    ${grp("Notes", [text && d.notes.trim() && item("rewrite", "Rewrite notes"), d.notes.trim() && item("history", "Notes history")])}
    <hr>${d.has_audio ? `<button role="menuitem" data-p="delaudio" type="button">Delete audio, keep text</button>` : ""}<button role="menuitem" class="danger" data-p="delete" type="button">Delete note</button></div>`;
}
function bindMenu() {
  const N = S.N;
  document.querySelectorAll("#menu [data-ex]").forEach((a) => a.onclick = async (e) => {
    e.preventDefault(); const inc = $("#inc").checked; N.noTranscript = !inc;
    if (a.dataset.ex !== "md" && !await ensureExtra(a.dataset.ex)) return;
    location.href = `/api/session/${encodeURIComponent(N.id)}/export?fmt=${a.dataset.ex}&transcript=${inc ? 1 : 0}`; N.menu = null; setTimeout(paintActions, 50);
  });
  const ics = $("#ics"); if (ics) ics.onclick = async () => { N.menu = null; paintActions(); toast("Looking for dates in your notes...", "info", 2500);
    try { const r = await fetch(`/api/session/${encodeURIComponent(N.id)}/deadlines.ics`); if (!r.ok) throw new Error((await r.json()).error); const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = "deadlines.ics"; a.click(); toast("Saved deadlines.ics. Open it to add them to your calendar."); } catch (e) { fail(e); } };
  const c = $("#copy"); if (c) c.onclick = async () => { try { await navigator.clipboard.writeText(N.data.notes || N.data.segments.map((g) => g.text).join("\n")); toast("Copied."); } catch (e) { toast("Couldn't copy. Select the text and copy it instead.", "error"); } N.menu = null; paintActions(); };
  document.querySelectorAll("#menu [data-p]").forEach((b) => b.onclick = () => {
    N.menu = null;
    if (b.dataset.p === "delete") { paintActions(); return deleteNote(); }  // no confirm: Undo appears instead
    N.panel = b.dataset.p; paintActions(); paintPanel();
  });
}
document.addEventListener("click", (e) => { if (S.N && S.N.menu && !e.target.closest(".actions")) { S.N.menu = null; paintActions(); } });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.N && (S.N.menu || S.N.panel)) { S.N.menu = null; S.N.panel = null; paintActions(); paintPanel(); } });

function paintPanel() {
  const N = S.N, el = $("#panel"); if (!el) return;
  if (!N.panel) { el.innerHTML = ""; return; }
  const d = N.data;
  if (N.panel === "translate") {
    const langs = S.state.translate_languages;
    el.innerHTML = `<div class="section"><div class="row"><div class="field"><label for="lang">Translate into</label><select id="lang">${langs.map((l) => `<option>${esc(l)}</option>`).join("")}</select></div>
      <button class="btn btn-primary" id="do" type="button">Translate</button><button class="btn-text quiet" id="no" type="button">Cancel</button></div>
      <span class="hint">${d.notes.trim() ? "Translates your notes." : "Translates the transcript, since there are no notes yet."} Needs the AI helper (Ollama) running.</span></div>`;
    $("#do").onclick = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/translate`, { body: { language: $("#lang").value } }); N.panel = null; paintPanel(); } catch (e) { fail(e); } };
  } else if (N.panel === "rewrite") {
    el.innerHTML = `<div class="section"><div class="row"><div class="field"><label for="rw-tpl">Note style</label><select id="rw-tpl">${Object.entries(S.state.templates).map(([k, v]) => `<option value="${k}" ${k === (d.meta.template || S.state.settings.template) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
      <button class="btn btn-primary" id="do" type="button" ${N.streaming ? "disabled" : ""}>Rewrite notes</button><button class="btn-text quiet" id="no" type="button">Cancel</button></div>
      <span class="hint">Writes the notes again from the transcript. The current ones are kept under More, Notes history.</span></div>`;
    $("#do").onclick = async () => { try { await saveMeta({ template: $("#rw-tpl").value }); await api(`/api/session/${encodeURIComponent(N.id)}/make-notes`, { body: {} }); N.panel = null; paintPanel(); } catch (e) { fail(e); } };
  } else if (N.panel === "speakers") {
    el.innerHTML = `<div class="section"><div class="row"><div class="field"><label for="cnt">How many people spoke? (optional)</label><input id="cnt" type="text" inputmode="numeric" style="width:8rem" placeholder="Not sure"></div>
      <button class="btn btn-primary" id="do" type="button">Label speakers</button><button class="btn-text quiet" id="no" type="button">Cancel</button></div>
      <label class="check"><input type="checkbox" id="sep"><span>Also pull apart people talking over each other<small>Slower, with a 90 MB download the first time. It adds the words it recovers under each speaker, and isn't perfect in an echoey or noisy room.</small></span></label>
      <span class="hint">It listens to the saved audio and tags each line Speaker 1, Speaker 2 and so on. The first time it downloads about 35 MB. If two people got merged, run it again and enter how many people spoke.</span></div>`;
    $("#do").onclick = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/${$("#sep").checked ? "separate" : "speakers"}`, { body: { count: $("#cnt").value.trim() } }); N.panel = null; paintPanel(); } catch (e) { fail(e); } };
  } else if (N.panel === "polish") {
    const model = ["base", "tiny"].includes(S.state.auto_model) ? "small" : "turbo";  // the most accurate this computer can manage
    el.innerHTML = `<div class="section"><div class="row"><button class="btn btn-primary" id="do" type="button">Improve transcript</button><button class="btn-text quiet" id="no" type="button">Cancel</button></div>
      <span class="hint">Listens to the saved audio again with a more accurate speech model. It takes a while, and the first time may download up to 1.6 GB. Speaker labels are cleared, and the old transcript is kept as a backup file.</span></div>`;
    $("#do").onclick = async () => { try { const j = await api(`/api/session/${encodeURIComponent(N.id)}/polish`, { body: { model } }); if (j && j.id) { S.jobs[j.id] = j; paintRunning(); } N.panel = null; paintPanel(); paintJobs(); } catch (e) { fail(e); } };
  } else if (N.panel === "history") {
    el.innerHTML = `<div class="section"><h2>Notes history</h2><ul class="files" id="vers"><li class="hint">Loading...</li></ul><button class="btn-text quiet" id="no" type="button">Close</button></div>`;
    api(`/api/session/${encodeURIComponent(N.id)}/versions`).then((r) => {
      $("#vers").innerHTML = r.versions.length ? r.versions.map((v) => `<li><span>${esc(when(v.when, true))}: ${esc(v.preview)}...</span><button class="btn-text" data-v="${v.id}" type="button">Restore</button></li>`).join("") : `<li class="hint">No earlier versions yet. One is kept each time notes are rewritten.</li>`;
      document.querySelectorAll("[data-v]").forEach((b) => b.onclick = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/restore`, { body: { id: b.dataset.v } }); toast("Restored. The version you replaced is in the history too."); N.panel = null; await reloadNote(); paintAll(); } catch (e) { fail(e); } });
    }).catch(fail);
  } else if (N.panel === "study") {
    const base = `/api/session/${encodeURIComponent(N.id)}/study`;
    el.innerHTML = `<div class="section"><h2>Flashcards and practice questions</h2>
      <div class="row"><button class="btn btn-primary" id="mk-cards" type="button">Make flashcards</button><button class="btn" id="mk-qs" type="button">Make practice questions</button><a class="btn" id="anki" href="${base}.csv" download hidden>Export for Anki</a><button class="btn-text quiet" id="no" type="button">Close</button></div>
      <span class="hint">Made from the notes, or from the transcript if there are no notes yet. Needs the AI helper (Ollama) running. Making them again replaces the last set. To use them in Anki: File, Import, then choose the exported file.</span><div id="study-out"></div></div>`;
    const make = (kind) => api(base, { body: { kind } }).then(() => toast("Making them now. They appear here when they are ready.", "info", 4000)).catch(fail);
    $("#mk-cards").onclick = () => make("cards"); $("#mk-qs").onclick = () => make("questions");
    api(base).then((r) => {
      const list = (title, items) => items.length ? `<h3>${title} (${items.length})</h3><ul class="cards">${items.map((c) => `<li><details><summary>${esc(c.q)}</summary><p>${esc(c.a)}</p></details></li>`).join("")}</ul>` : "";
      $("#study-out").innerHTML = list("Flashcards", r.cards) + list("Practice questions", r.questions) + unheardHtml(r.unheard);
      $("#anki").hidden = !(r.cards.length || r.questions.length);
      if (r.cards.length) $("#mk-cards").textContent = "Make flashcards again";
      if (r.questions.length) $("#mk-qs").textContent = "Make questions again";
    }).catch(fail);
  } else if (N.panel === "recipe") {
    el.innerHTML = `<div class="section"><h2>Run a saved prompt</h2><div id="rc-body"><p class="hint">Loading...</p></div></div>`;
    const draw = async () => {
      let rec, res;
      try { rec = (await api("/api/prompts")).recipes; res = (await api(`/api/results?note=${encodeURIComponent(N.id)}`)).results; } catch (e) { return fail(e); }
      const box = $("#rc-body"); if (!box) return;
      box.innerHTML = rec.length ? `<div class="row"><div class="field"><label for="rc">Saved prompt</label>${recipeSelect("rc", rec)}</div><button class="btn btn-primary" id="do" type="button">Run on this note</button><button class="btn-text quiet" id="no" type="button">Close</button></div>
        <span class="hint">Runs on the notes, or on the transcript if there are no notes yet. Needs the AI helper (Ollama) running. Write or change prompts under Settings, Study tools.</span>${resultsHtml(res)}`
        : `<p class="hint">You have no saved prompts yet. Add one under <a href="#/settings">Settings</a>, Study tools.</p><button class="btn-text quiet" id="no" type="button">Close</button>`;
      if ($("#do")) $("#do").onclick = () => api(`/api/session/${encodeURIComponent(N.id)}/recipe`, { body: { id: $("#rc").value } }).then(() => toast("Running it now. The answer appears here when it is ready.", "info", 4000)).catch(fail);
      const no = $("#no"); if (no) no.onclick = () => { N.panel = null; paintPanel(); };
      bindResults(box, res, draw);
    };
    draw();
  } else if (N.panel === "factcheck") {
    el.innerHTML = `<div class="section"><h2>Check against slides</h2><ul class="files" id="fc"><li class="hint">Checking...</li></ul><button class="btn-text quiet" id="no" type="button">Close</button></div>`;
    const base = `/api/session/${encodeURIComponent(N.id)}/factcheck`;
    const draw = (r) => {
      $("#fc").innerHTML = !r.have_slides ? `<li class="hint">This note's module has no slides yet. Add a PowerPoint or PDF to the module under Modules, then check again.</li>`
        : r.items.length ? r.items.map((x, i) => `<li><span>"${esc(x.word)}" might be <b>${esc(x.suggestion)}</b> (${esc(x.where)}). Heard ${x.count} time${x.count > 1 ? "s" : ""}: <em>${esc(x.context.length > 90 ? x.context.slice(0, 90) + "..." : x.context)}</em></span><button class="btn-text" data-fix="${i}" type="button">Fix everywhere</button><button class="btn-text quiet" data-ign="${i}" type="button">It's right</button></li>`).join("")
        : `<li class="hint">Nothing looks off. Every unusual word either matches your slides or isn't close to a slide term.</li>`;
      document.querySelectorAll("[data-fix]").forEach((b) => b.onclick = async () => { const x = r.items[+b.dataset.fix]; try { const k = await api(base, { body: { word: x.word, suggestion: x.suggestion } }); toast(`Fixed in ${k.changed} line${k.changed === 1 ? "" : "s"}. New recordings fix it automatically.`); await reloadNote(); paintAll(); r.items.splice(+b.dataset.fix, 1); draw(r); } catch (e) { fail(e); } });
      document.querySelectorAll("[data-ign]").forEach((b) => b.onclick = async () => { const x = r.items[+b.dataset.ign]; try { await api(base, { body: { word: x.word, ignore: true } }); r.items.splice(+b.dataset.ign, 1); draw(r); } catch (e) { fail(e); } });
    };
    api(base).then(draw).catch(fail);
  } else if (N.panel === "delaudio") {
    el.innerHTML = `<div class="section"><p><strong>Delete the audio for this note?</strong> The transcript and notes stay. You won't be able to replay it.</p>
      <div class="row"><button class="btn btn-danger" id="do" type="button">Delete audio</button><button class="btn-text quiet" id="no" type="button">Keep it</button></div></div>`;
    $("#do").onclick = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/delete-audio`, { body: {} }); toast("Audio deleted."); N.panel = null; await reloadNote(); paintAll(); } catch (e) { fail(e); } };
  } else if (N.panel === "delete") {
    el.innerHTML = `<div class="section"><p><strong>Delete this note?</strong> It goes to the ${S.state.platform === "darwin" ? "Trash" : "Recycle Bin"}, so you can get it back from there.</p>
      <div class="row"><button class="btn btn-danger" id="do" type="button">Delete note</button><button class="btn-text quiet" id="no" type="button">Keep it</button></div></div>`;
    $("#do").onclick = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/delete`, { body: {} }); toast("Note deleted."); location.hash = "#/"; loadSessions(); } catch (e) { fail(e); } };
  }
  const no = $("#no"); if (no) no.onclick = () => { N.panel = null; paintPanel(); };
  const first = el.querySelector("select,input,button"); if (first) first.focus();
}
function paintJobs() {
  const N = S.N, el = $("#jobs"); if (!el || !N) return;
  const mine = Object.values(S.jobs).filter((j) => j.session === N.id && !j.done);
  const label = { polish: "Improving the transcript", notes: "Writing notes", translate: "Translating", speakers: "Labelling speakers", study: "Making revision material", recipe: "Running a saved prompt", separate: "Separating overlapping voices", import: "Transcribing" };
  el.innerHTML = mine.map((j) => {
    const p = jobPct(j), left = p != null && j.eta != null ? " · " + fmtLeft(j.eta) : "";
    return `<p class="writing"><span class="dot pulse"></span>${esc((j.message && j.message !== "Starting..." ? j.message : (label[j.kind] || "Working") + "...") + left)}</p>` +
      `<div class="bar ${p == null ? "wait" : ""}" role="progressbar" aria-valuemin="0" aria-valuemax="100" ${p == null ? "" : `aria-valuenow="${p}"`} aria-label="${esc(label[j.kind] || "Working")}"><i style="width:${p == null ? 35 : p}%"></i></div>`;
  }).join("");
}

// numbers the AI wrote that were never said, typed or on a slide (lt/factcheck.py)
const unheardHtml = (list) => (list && list.length ? `<p class="unheard">Not heard in the lecture: ${list.map(esc).join(", ")}. Check these.</p>` : "");

/* notes / transcript bodies */
let notesRaf = 0;
function schedulePaintNotes() { if (!notesRaf) notesRaf = requestAnimationFrame(() => { notesRaf = 0; paintNotes(); }); }
function paintNotes() {
  const N = S.N, el = $("#tab-body"); if (!el || !N) return;
  const d = N.data;
  if (N.tab.startsWith("tr:")) { el.innerHTML = `<div class="notes">${md(N.trText)}</div>`; return; }
  if (N.tab !== "notes") return;
  if (N.editing) {
    el.innerHTML = `<label class="sr" for="ed">Edit notes</label><textarea class="notes-editor" id="ed">${esc(d.notes)}</textarea><p class="hint">Changes save automatically.</p>`;
    const ed = $("#ed"); ed.focus(); ed.oninput = debounce(() => { N.data.notes = ed.value; api(`/api/session/${encodeURIComponent(N.id)}/notes`, { body: { text: ed.value } }).then((r) => { N.data.unheard = r.unheard; }).catch(fail); }, 700);
    return;
  }
  const live = d.live_notes && d.live_notes.trim();
  if (d.notes.trim() || N.streaming) { el.innerHTML = `${N.streaming ? "" : pointsHtml(d)}<div class="notes ${N.streaming ? "caret" : ""}">${md(d.notes)}</div>${N.streaming ? "" : unheardHtml(d.unheard)}`; bindPoints(el); return; }
  if (d.live) {
    if ($("#mine")) {  // already typing here: only refresh the AI notes underneath, never the box
      const box = $("#live-notes"), html = live ? md(d.live_notes) : "";
      if (box) box.innerHTML = html; else if (live) $("#mine").closest(".field").insertAdjacentHTML("afterend", `<div class="notes" id="live-notes">${html}</div>`);
      return;
    }
    el.innerHTML = `<div class="field"><label for="mine">Your notes</label><textarea class="notes-editor" id="mine" style="min-height:40vh" placeholder="Type your own points as you go. Each line is stamped with the time. When you stop, they're merged into the finished notes, and tapping a point later replays that moment.">${esc(d.my_notes || "")}</textarea></div>${live ? `<div class="notes" id="live-notes">${md(d.live_notes)}</div>` : ""}`;
    const m = $("#mine"); m.addEventListener("keydown", stampTyping);
    m.oninput = debounce(() => { N.data.my_notes = m.value; api(`/api/session/${encodeURIComponent(N.id)}/mynotes`, { body: { text: m.value } }).catch(fail); }, 600);
    return;
  }
  if (!d.segments.length) { el.innerHTML = `<div class="empty"><h3>Nothing was heard.</h3><p>Check that the right microphone or computer audio was on, then try again.</p></div>`; return; }
  el.innerHTML = pointsHtml(d) + `<div class="empty"><h3>No notes yet.</h3><p>Press Write notes to turn the transcript into a summary, key points and definitions. This uses the AI helper (Ollama) on your computer.</p></div>`; bindPoints(el);
}
// Typed points get the recording time at the start of each line, like [12:03], so tapping one later can replay that moment.
const nowT = () => S.paused ? S.pausedAt : Date.now() / 1000 - S.started;
function stampTyping(e) {  // the stamp goes in when you start typing on an empty line
  const m = e.target;
  if (!S.started || e.key.length !== 1 || e.ctrlKey || e.metaKey || e.altKey) return;
  const a = m.selectionStart;
  if (m.value.slice(m.value.lastIndexOf("\n", a - 1) + 1, a).trim()) return;
  m.setRangeText(`[${fmtTime(nowT())}] `, a, m.selectionEnd, "end");
  m.dispatchEvent(new Event("input"));
}
const POINT_LEAD = 10;  // replay starts a little before a point was typed, since you type after you hear it
function pointsHtml(d) {
  const pts = d.points || []; if (d.live || !pts.length) return "";
  return `<details class="points" open><summary>Your typed points (${pts.length})</summary><ul>${pts.map((p, i) => `<li><button class="time" type="button" data-pt="${i}" ${d.has_audio ? `aria-label="Replay from ${fmtTime(Math.max(0, p.t - POINT_LEAD))}"` : `tabindex="-1"`}>${fmtTime(p.t)}</button><span>${esc(p.text)}</span></li>`).join("")}</ul>${d.has_audio ? `<p class="hint">Tap a time to replay from ${POINT_LEAD} seconds earlier.</p>` : ""}</details>`;
}
function bindPoints(el) {
  const N = S.N, d = N.data;
  el.querySelectorAll("[data-pt]").forEach((b) => b.onclick = () => { if (d.has_audio) playFrom(Math.max(0, d.points[+b.dataset.pt].t - POINT_LEAD)); });
}
function toggleEdit() { const N = S.N; N.editing = !N.editing; paintActions(); paintNotes(); }

const isFlagged = (g, d) => (d.flags || []).some((t) => g.t1 >= t - 15 && g.t0 <= t + 3);
function lineHtml(g, i, d) {
  const who = (d.meta.timeless ? "" : "") + (g.speaker || (multiSource(d) ? srcName(g.source) : ""));
  const time = d.meta.timeless ? "" : `<button class="time" type="button" data-i="${i}" ${d.has_audio ? `aria-label="Play from ${fmtTime(g.t0)}"` : "tabindex=\"-1\""}>${fmtTime(g.t0)}</button>`;
  const prev = i ? d.segments[i - 1].t0 : -1;
  const gap = (d.meta.pauses || []).filter((p) => p.t > prev && p.t <= g.t0).map((p) => `<div class="pause-mark">⏸ Paused${p.s ? ` for ${fmtLen(p.s)}` : ""}</div>`).join("");
  return gap + `<div class="line ${d.meta.timeless ? "timeless" : ""}" id="ln${i}">${time}<div ${d.live || d.meta.timeless ? "" : 'class="ltext" tabindex="0" title="Double-click, or press Enter, to fix this line"'}>${isFlagged(g, d) ? `<span class="star" title="Flagged"><span class="sr">Flagged: </span>★ </span>` : ""}${who ? `<button class="who" type="button" data-i="${i}" title="Click to rename ${esc(who)}">${esc(who)}</button>` : ""}${esc(g.text)}${g.orig ? ` <span class="hint" title="${esc(`Translated from ${LANG_NAMES[g.lang] || g.lang}. They said: ${g.orig}`)}"><span class="sr">(translated from ${esc(LANG_NAMES[g.lang] || g.lang)})</span>🌐</span>` : ""}${g.separated ? ` <span class="hint" title="Recovered by separating overlapping voices"><span class="sr">(recovered from an overlap)</span>⇄</span>` : ""}</div></div>`;
}
const srcName = (l) => /\(computer audio\)$/.test(l) ? "Computer audio" : "Microphone";
const LANG_NAMES = { vi: "Vietnamese", zh: "Chinese", ms: "Malay", ta: "Tamil", ja: "Japanese", ko: "Korean", fr: "French", de: "German", es: "Spanish", id: "Indonesian", th: "Thai", hi: "Hindi" };
const multiSource = (d) => new Set(d.segments.map((g) => g.source)).size > 1;
function paintTranscript() {
  const N = S.N, el = $("#tab-body"); if (!el || !N || N.tab !== "transcript") return;
  const d = N.data;
  const near = view.parentElement.scrollHeight - view.parentElement.scrollTop - view.parentElement.clientHeight < 160;
  let h = "";
  if (!d.speakers.length && !d.meta.timeless) h += `<datalist id="people">${(d.people || []).map((x) => `<option value="${esc(x)}">`).join("")}</datalist>`;
  if (d.speakers.length) h += `<div class="speaker-edit">${d.speakers.map((s) => `<span><label class="sr" for="sp-${esc(s)}">Rename ${esc(s)}</label><input id="sp-${esc(s)}" list="people" data-old="${esc(s)}" value="${esc(s)}"></span>`).join("")}<datalist id="people">${(d.people || []).map((x) => `<option value="${esc(x)}">`).join("")}</datalist><span class="hint">Rename a speaker, then press Enter. Type another speaker's name to merge the two. Names are remembered for this module.</span></div>`;
  if (!d.live && d.segments.length && !d.meta.timeless) h += `<p class="hint">Misheard a word? Double-click the line to fix it. The app remembers the fix for this module. Click a speaker's name to rename them everywhere.</p>`;
  const first = !d.live && d.segments.length > 300 ? 300 : d.segments.length;  // a very long lecture opens at once; the rest follows
  h += `<div class="transcript ${d.has_audio ? "has-audio" : ""}" id="tr">${d.segments.slice(0, first).map((g, i) => lineHtml(g, i, d)).join("")}`;
  if (d.live) h += `<div id="interim"></div>`;
  h += `</div>`;
  if (!d.segments.length) h = d.live ? `<p class="live-hint" id="hint">Waiting for speech... words will appear here as they're spoken. Want to jot your own points? Use the Notes tab.</p><div id="interim"></div>` : `<div class="empty"><h3>No transcript.</h3></div>`;
  el.innerHTML = h;
  document.querySelectorAll(".speaker-edit input").forEach((i) => i.onchange = async () => { try { await api(`/api/session/${encodeURIComponent(N.id)}/rename-speaker`, { body: { old: i.dataset.old, new: i.value } }); await reloadNote(); paintTranscript(); } catch (e) { fail(e); } });
  const tr = $("#tr");
  if (tr && first < d.segments.length) fillLines(tr, d, first);
  if (tr) {  // one set of listeners for the whole transcript, however long it is
    tr.onclick = (e) => { const w = e.target.closest(".who"); if (w) return renameWho(w); const b = e.target.closest(".time"); if (b) playFrom(d.segments[+b.dataset.i].t0); };
    if (!d.live) {
      tr.ondblclick = (e) => { const box = e.target.closest(".ltext"); if (box && !e.target.closest(".who")) editLine(box); };
      tr.onkeydown = (e) => { if (e.key === "Enter" && e.target.classList && e.target.classList.contains("ltext")) editLine(e.target); };
    }
  }
  paintInterim();
  if (d.live && near) view.parentElement.scrollTo({ top: view.parentElement.scrollHeight });
}
// click a speaker's name in the transcript to rename them everywhere (type an existing name to merge two speakers)
function renameWho(btn) {
  const N = S.N, g = N.data.segments[+btn.dataset.i], old = btn.textContent;
  const inp = document.createElement("input");
  inp.className = "input who-edit"; inp.value = old; inp.setAttribute("list", "people"); inp.setAttribute("aria-label", `New name for ${old}`);
  btn.replaceWith(inp); inp.focus(); inp.select();
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true;
    const v = inp.value.trim();
    if (save && v && v !== old) {
      try {
        const body = g.speaker ? { old: g.speaker, new: v } : { source: g.source, new: v };
        await api(`/api/session/${encodeURIComponent(N.id)}/rename-speaker`, { body });
        await reloadNote();
      } catch (e) { fail(e); }
    }
    paintTranscript();
  };
  inp.onkeydown = (e) => { if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); e.stopPropagation(); };
  inp.onblur = () => finish(true);
}
let fillJob = null;
function fillLines(tr, d, from) {
  const step = () => {
    if (!fillJob || fillJob.tr !== tr) return;
    if (!tr.isConnected) { fillJob = null; return; }  // the transcript was left before it finished filling
    const to = Math.min(from + 400, d.segments.length);
    tr.insertAdjacentHTML("beforeend", d.segments.slice(from, to).map((g, k) => lineHtml(g, from + k, d)).join(""));
    from = to;
    if (from < d.segments.length) fillJob.timer = setTimeout(step, 0); else fillJob = null;
  };
  fillJob = { tr, step: () => { while (fillJob && fillJob.tr === tr) { clearTimeout(fillJob.timer); step(); } } };  // each step fills more, or clears the job
  fillJob.timer = setTimeout(step, 0);
}
const finishLines = () => { if (fillJob) fillJob.step(); };  // before anything looks for a line by number
function editLine(box) {
  const N = S.N, d = N.data, i = +box.parentElement.id.slice(2), g = d.segments[i];
  box.innerHTML = `<label class="sr" for="fx">Fix this line</label><input class="input" id="fx" value="${esc(g.text)}">`;
  const inp = $("#fx"); inp.focus();
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true; const v = inp.value.trim();
    if (save && v && v !== g.text) {
      try { const r = await api(`/api/session/${encodeURIComponent(N.id)}/segment`, { body: { index: i, text: v } }); g.text = v;
        const l = Object.entries(r.learned); if (l.length) toast(`Learned: ${l.map(([a, b]) => `"${a}" becomes "${b}"`).join(", ")}. It'll be fixed automatically next time.`, "info", 7000); } catch (e) { fail(e); }
    }
    paintTranscript();
  };
  inp.onkeydown = (e) => { if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); };
  inp.onblur = () => finish(true);
}
/* a new line at the end only adds one row, so long lectures stay smooth */
function appendLine(i) {
  const N = S.N, d = N.data, tr = $("#tr");
  if (!tr) return false;
  const sc = view.parentElement, near = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 160;
  const slot = $("#interim"); const html = lineHtml(d.segments[i], i, d);
  if (slot) slot.insertAdjacentHTML("beforebegin", html); else tr.insertAdjacentHTML("beforeend", html);
  if (near) sc.scrollTo({ top: sc.scrollHeight });
  return true;
}
/* the words being typed */
function setTarget(label, text) {
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length) S.target[label] = words; else { delete S.target[label]; delete S.typed[label]; }
  paintInterim();
}
setInterval(() => {
  let changed = false;
  for (const [label, tgt] of Object.entries(S.target)) {
    const shown = S.typed[label] || [];
    let keep = 0; while (keep < shown.length && keep < tgt.length && shown[keep] === tgt[keep]) keep++;
    const next = shown.slice(0, keep);
    if (next.length < tgt.length) { const backlog = tgt.length - next.length; next.push(...tgt.slice(next.length, next.length + 1 + Math.floor(backlog / 5))); }
    if (next.join(" ") !== shown.join(" ")) { S.typed[label] = next; changed = true; }
  }
  if (changed) paintInterim();
}, 70);
function paintInterim() {
  const el = $("#interim"), N = S.N; if (!el || !N) return;
  const multi = Object.keys(S.typed).length > 1 || multiSource(N.data);
  el.innerHTML = Object.entries(S.typed).filter(([, w]) => w.length).map(([label, w]) => `<div class="line timeless interim"><div>${multi ? `<span class="who">${esc(srcName(label))}</span>` : ""}${esc(w.join(" "))}</div></div>`).join("");
  const hint = $("#hint"); if (hint && el.innerHTML) hint.remove();
  const sc = view.parentElement; if (el.innerHTML && sc.scrollHeight - sc.scrollTop - sc.clientHeight < 200) sc.scrollTo({ top: sc.scrollHeight });
}

/* audio */
let playerWatch = null;
function trackPlayer() {  // the Ask box sits just above the audio player, whatever its height (it wraps to two rows on a phone)
  const root = document.documentElement.style, p = $("#player .player");
  if (playerWatch) { playerWatch.disconnect(); playerWatch = null; }
  root.setProperty("--player-h", (p ? p.offsetHeight : 0) + "px");
  if (p && window.ResizeObserver) { playerWatch = new ResizeObserver(() => root.setProperty("--player-h", p.offsetHeight + "px")); playerWatch.observe(p); }
}
function paintPlayer() {
  const N = S.N, el = $("#player"); if (!el) return;
  if (!N.data.has_audio) { el.innerHTML = ""; trackPlayer(); return; }
  const cur = $("#aud"); if (cur && cur.getAttribute("src") === `/api/session/${encodeURIComponent(N.id)}/audio`) return;  // already there: rebuilding it would stop the replay
  if (S.rate == null) { S.rate = 1; try { const r = +localStorage.getItem("lt-rate"); if ([1, 1.5, 2].includes(r)) S.rate = r; } catch (e) { /* private window: start at normal speed */ } }
  el.innerHTML = `<div class="player"><div class="player-row"><button class="btn" id="back" type="button" aria-label="Back 10 seconds" title="Back 10 seconds">&#8634; 10s</button>
    <audio id="aud" controls preload="metadata" src="/api/session/${encodeURIComponent(N.id)}/audio"></audio>
    <div class="seg" role="group" aria-label="Playback speed">${[1, 1.5, 2].map((r) => `<button class="btn" type="button" data-rate="${r}" aria-pressed="${r === S.rate}">${r}x</button>`).join("")}</div></div></div>`;
  trackPlayer();
  const a = $("#aud"); a.ontimeupdate = () => highlight(a.currentTime);
  a.playbackRate = S.rate;
  a.onloadedmetadata = () => { a.playbackRate = S.rate; };  // some browsers reset it when the file loads
  $("#back").onclick = () => { a.currentTime = Math.max(0, a.currentTime - 10); };
  el.querySelectorAll("[data-rate]").forEach((b) => b.onclick = () => {
    S.rate = +b.dataset.rate; a.playbackRate = S.rate;
    el.querySelectorAll("[data-rate]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    try { localStorage.setItem("lt-rate", String(S.rate)); } catch (e) { /* just not remembered */ }
  });
}
function playFrom(t) { const a = $("#aud"); if (!a) return; a.currentTime = t; a.play().catch(() => {}); }
function highlight(t) {
  const segs = S.N && S.N.data.segments; if (!segs) return;
  let idx = -1; for (let i = 0; i < segs.length; i++) { if (segs[i].t0 <= t + 0.2) idx = i; else break; }
  document.querySelectorAll(".line.playing").forEach((l) => l.classList.remove("playing"));
  if (idx >= 300) finishLines();
  const l = $("#ln" + idx); if (l) l.classList.add("playing");
}

/* ask */
function paintDock() {
  const N = S.N, el = $("#ask-dock"); if (!el) return;
  if (N.data.live || !N.data.segments.length) { el.innerHTML = ""; return; }
  el.innerHTML = askForm(N.id, "Ask about this note");
  bindAsk(N.id);
}
function askForm(scope, ph) {
  return `<div id="answer"></div><form class="ask-row" id="ask-form"><label class="sr" for="q">${esc(ph)}</label><input class="input" id="q" type="text" placeholder="${esc(ph)}..." autocomplete="off"><button class="btn btn-primary" type="submit">Ask</button></form>`;
}
function bindAsk(scope) {
  $("#ask-form").onsubmit = async (e) => {
    e.preventDefault(); const q = $("#q").value.trim(); if (!q) return;
    const ans = $("#answer"); ans.innerHTML = `<div class="answer"><span class="caret">Thinking</span></div>`;
    try {
      const r = await api("/api/ask", { body: { question: q, session: scope } });
      ans.innerHTML = `<div class="answer">${esc(r.answer)}${r.sources.length ? `<div class="src">${r.sources.map(esc).join("<br>")}</div>` : ""}</div>`;
    } catch (err) { ans.innerHTML = ""; fail(err); }
  };
}
function askView() {
  view.innerHTML = `<div class="page"><h1 class="page-title">Ask Your Notes</h1><p class="lede">Ask a question and get an answer from your own transcripts and course slides, with where it came from.</p>
    <div style="margin-top:12px">${askForm(null, "Ask all your notes")}</div></div>`;
  bindAsk(null); $("#q").focus();
}

/* ---------- modules */
/* saved prompts: the results they make are shown the same way on a note and on a module */
const recipeSelect = (id, list) => `<select id="${id}">${list.map((r) => `<option value="${esc(r.id)}">${esc(r.name)}</option>`).join("")}</select>`;
function resultsHtml(list) {
  return list.map((r) => `<details class="result" data-id="${esc(r.id)}"><summary>${esc(r.recipe)}, ${esc(when(r.created, true))}</summary><div class="notes">${md(r.text)}</div>
    <div class="row"><button class="btn" data-copy type="button">Copy</button><button class="btn" data-save type="button">Save as file</button><button class="btn-text quiet" data-del type="button">Delete</button></div></details>`).join("");
}
function bindResults(el, list, again) {
  el.querySelectorAll(".result").forEach((box) => {
    const r = list.find((x) => x.id === box.dataset.id);
    box.querySelector("[data-copy]").onclick = async () => { try { await navigator.clipboard.writeText(r.text); toast("Copied."); } catch (e) { toast("Couldn't copy. Select the text and copy it instead.", "error"); } };
    box.querySelector("[data-save]").onclick = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([r.text], { type: "text/markdown" })); a.download = `${r.recipe} - ${r.title}.md`.replace(/[\\/:*?"<>|]+/g, "_"); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); };
    box.querySelector("[data-del]").onclick = () => api(`/api/results/${encodeURIComponent(r.id)}`, { method: "DELETE" }).then(again).catch(fail);
  });
}
async function modulesView() {
  view.innerHTML = `<div class="page"><h1 class="page-title">Modules</h1><p class="lede">Add the lecturer's slides or documents for a module. The app learns the names and jargon, so they're spelled right when you record, and it uses the slides when you ask questions.</p><div id="mods"><p class="hint">Loading...</p></div>
    <form class="row" id="newmod" style="margin-top:14px"><label class="sr" for="nm">New module name</label><input class="input" id="nm" style="max-width:16rem" placeholder="Module name, e.g. ACC201"><button class="btn" type="submit">Add module</button></form></div>`;
  $("#newmod").onsubmit = (e) => { e.preventDefault(); const n = $("#nm").value.trim(); if (!n) return; (S.extraModules = S.extraModules || new Set()).add(n); (S.openModules = S.openModules || new Set()).add(n); $("#nm").value = ""; paintModules(); };
  paintModules();
}
async function paintModules() {
  S.resultLoaders = []; S.onResults = () => (S.resultLoaders || []).forEach((f) => f());
  let list = [], recipes = [];
  try { list = (await api("/api/modules")).modules; recipes = (await api("/api/prompts")).recipes; } catch (e) { fail(e); }
  for (const n of S.extraModules || []) if (!list.find((m) => m.name === n)) list.push({ name: n, files: [], terms: 0 });
  const el = $("#mods"); if (!el) return;
  if (!list.length) { el.innerHTML = `<div class="empty"><h3>No modules yet.</h3><p>Add one below, then drop in its slides.</p></div>`; return; }
  const open = S.openModules = S.openModules || new Set();  // which ones stay open when the list repaints
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  el.innerHTML = list.map((m, i) => `<details class="module" data-n="${esc(m.name)}" ${open.has(m.name) ? "open" : ""}><summary><h2>${esc(m.name)}</h2> <span class="hint">${count(m.files.length, "file")}, ${count(m.terms, "term")}</span></summary><div class="module-body">
    <ul class="files">${m.files.map((f) => `<li><span>${esc(f)}</span><button class="btn-text quiet" data-rm="${esc(f)}" type="button">Remove</button></li>`).join("") || `<li class="hint">No files yet.</li>`}</ul>
    <label class="drop" data-drop="${i}">Drop slides here, or <span class="btn-text">choose files</span><input type="file" multiple hidden accept=".pdf,.pptx,.docx,.txt,.md"></label>
    <div class="field"><label for="t${i}">Key terms (${m.terms})</label><textarea id="t${i}" data-terms placeholder="Names, standards and jargon, separated by commas"></textarea><span class="hint">Edit freely. These help the app spell things right.</span></div>
    <div class="row"><button class="btn" data-ai type="button">Find more terms with AI</button></div>
    <div class="field" data-rc hidden><label for="rc${i}">Saved prompt for the whole module</label><div class="row">${recipeSelect("rc" + i, recipes)}<button class="btn" data-run type="button">Run on all ${esc(m.name)} notes</button></div>
      <span class="hint">Runs over every note in this module, oldest first, then merges the answer into one. Long modules take a while. Needs the AI helper (Ollama) running.</span><div data-results></div></div></div></details>`).join("");
  el.querySelectorAll(".module").forEach(async (sec) => {
    const name = sec.dataset.n, base = `/api/modules/${encodeURIComponent(name)}`;
    sec.ontoggle = () => (sec.open ? open.add(name) : open.delete(name));
    try { sec.querySelector("[data-terms]").value = (await api(base)).terms.join(", "); } catch (e) { /* new module */ }
    sec.querySelector("[data-terms]").onchange = (e) => api(base + "/terms", { body: { terms: e.target.value } }).then(() => toast("Saved.", "info", 1500)).catch(fail);
    sec.querySelector("[data-ai]").onclick = () => api(base + "/suggest-terms", { body: {} }).then(() => toast("Looking for more terms...")).catch(fail);
    sec.querySelectorAll("[data-rm]").forEach((b) => b.onclick = async () => { try { await api(`${base}/files/${encodeURIComponent(b.dataset.rm)}`, { method: "DELETE" }); paintModules(); } catch (e) { fail(e); } });
    const rc = sec.querySelector("[data-rc]"), out = rc.querySelector("[data-results]");
    const showResults = async () => { try { const res = (await api(`/api/results?module=${encodeURIComponent(name)}`)).results; out.innerHTML = resultsHtml(res); bindResults(out, res, showResults); } catch (e) { /* the list stays as it was */ } };
    if (recipes.length) { rc.hidden = false; showResults(); }
    rc.querySelector("[data-run]").onclick = () => api(`${base}/recipe`, { body: { id: rc.querySelector("select").value } }).then(() => toast("Running it now. It can take a few minutes. The answer appears here when it is ready.", "info", 6000)).catch(fail);
    (S.resultLoaders = S.resultLoaders || []).push(showResults);
    const drop = sec.querySelector(".drop"), inp = drop.querySelector("input");
    const send = async (files) => { for (const f of files) { try { const r = await api(`${base}/files?name=${encodeURIComponent(f.name)}`, { raw: true, method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f }); toast(`${f.name}: found ${r.new_terms.length} new terms.`); } catch (e) { fail(e); } } paintModules(); };
    inp.onchange = () => send([...inp.files]);
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); }; drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); send([...e.dataTransfer.files]); };
  });
}

/* ---------- settings */
function settingsView() {
  const st = S.state, s = st.settings;
  const sel = (id, opts, val) => `<select id="${id}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(val) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  const more = (t) => `<details class="more"><summary>More</summary><p>${t}</p></details>`;
  const chk = (id, on, title, hint, extra) => `<label class="check"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span>${title}${hint ? `<small>${hint}</small>` : ""}</span></label>${extra ? more(extra) : ""}`;
  const sections = [["recording", "Recording"], ["speed", "Accuracy & speed"], ["notes", "Notes & AI"], ["study", "Study tools"], ["offline", "Offline & downloads"], ["privacy", "Privacy & data", "adv"], ["advanced", "Advanced", "adv"], ["display", "Display"], ["about", "Updates & help"]];
  view.innerHTML = `<div class="page" id="settings-page" data-level="basic"><h1 class="page-title">Settings</h1><p class="lede">The defaults work for most people. Changes save as you make them.</p>
  <div class="seg" role="group" aria-label="How much to show"><button class="btn" id="lv-basic" type="button" aria-pressed="true">Basic</button><button class="btn" id="lv-adv" type="button" aria-pressed="false">Advanced</button></div>
  <nav class="jump" aria-label="Jump to a settings group">${sections.map(([id, l, lv]) => `<button class="btn-text" type="button" data-jump="${id}" ${lv ? `data-level="${lv}"` : ""}>${l}</button>`).join("")}</nav>
  <section class="section" id="sec-recording"><h2>Recording</h2>
    <div class="row"><button class="btn" id="selftest" type="button">Test my setup</button><span class="hint">Checks your microphone, computer audio (it plays a short ping, so turn your volume up), the notes AI and speed. Speak while it runs.</span></div><ul class="files" id="selftest-out" aria-live="polite"></ul>
    <div class="field"><label for="language">Language being spoken</label>${sel("language", st.languages.map((l) => [l, l]), s.language)}</div>
    <div class="field"><label for="accent">Accent</label>${sel("accent", [["", "Standard"], ["singapore", "Singapore English (Singlish)"], ["vietnamese", "Vietnamese-accented English"]], s.accent || "")}<span class="hint">Tells the speech model what accent to expect. Applies from your next recording.</span></div>
    ${chk("live_typing", s.live_typing, "Show words as they're spoken", "Turns itself off if your computer can't keep up.")}
    <div class="field"><label for="glossary">Words to listen for</label><textarea id="glossary" placeholder="Names and jargon, separated by commas">${esc(s.glossary || "")}</textarea><span class="hint">Used for every recording. Module slides add to it.</span></div>
    <h3>Other languages</h3>
    ${chk("translate_to_en", s.translate_to_en, "Translate into English", "With Language set to English or Auto-detect, only the parts spoken in another language are translated. With another language set, everything is.", "Translations are rough, so treat them as a guide. In an English lecture, a translated part is marked with a small globe: hover over it to see the original words. Turbo can't translate, so a second speech model does that, using about 0.5 GB more memory. Imported recordings differ: with Language set to English nothing is translated, otherwise the whole recording is, and with Turbo that uses the smaller, less accurate model.")}
    <div data-level="adv"><div class="field"><label for="translate_model">Translator quality</label>${sel("translate_model", [["small", "Small (faster, rougher)"], ["medium", "Medium (better, 1.5 GB more memory)"]], s.translate_model || "small")}<span class="hint">For the English and Auto-detect case above. Small is the safe choice on 8 GB.</span></div></div>
    <div data-level="adv"><h3>Voices and noise</h3>
    ${chk("live_speakers", s.live_speakers, "Show speaker labels while recording", "Labels each voice Speaker 1, 2 and so on. Needs a small download.", "Click a label to rename it. It switches itself off if your computer can't keep up. When you stop, a fuller pass runs and keeps your names.")}
    ${chk("auto_separate", s.auto_separate, "Separate overlapping voices after recording", "Pulls apart people talking over each other once you stop.", "Needs a download of about 90 MB and takes a minute or two per meeting. Notes may be written before it finishes, so make them again afterwards.")}
    ${chk("reduce_noise", s.reduce_noise, "Reduce background noise", "Turns down hum and fans. Good for noisy rooms.")}</div>
  </section>
  <section class="section" id="sec-speed"><h2>Accuracy & speed</h2>
    <div class="field"><label for="whisper_model">Speech model</label>${sel("whisper_model", [["auto", `Automatic (${st.auto_model})`], ...st.models.map((m) => [m, (st.model_labels || {})[m] || m])], s.whisper_model)}
    <span class="hint">Automatic is fine. For accented English, pick turbo.</span>${more("Automatic picks a model that keeps up on this computer and rechecks its speed after your first recording. Turbo is the most accurate but downloads about 1.6 GB the first time and can lag on an older laptop. If the text lags, pick small or base.")}</div>
    ${chk("battery_mode", s.battery_mode, "Battery mode", "Uses the smaller speech model while unplugged. Live typing is always gentler on battery.", "Less accurate with accents. It switches back when you plug in. Download the small model first, using Ready for offline? below.")}
    <div data-level="adv"><div class="field"><label for="use_gpu">Graphics card</label>${sel("use_gpu", [["auto", "Use my NVIDIA card if it works"], ["off", "Always use the processor"]], s.use_gpu || "auto")}<span class="hint" id="gpu-sum"></span>
      <div class="row"><button class="btn" id="gpu-install" type="button" hidden>Install GPU support (about 1 GB)</button><button class="btn" id="gpu-remove" type="button" hidden>Remove GPU support</button></div></div>
    ${st.fast_mac_here ? `<div class="field"><label for="fast_mac">Mac speech engine</label>${sel("fast_mac", [["auto", "Use the fast Apple Silicon engine"], ["off", "Always use the standard engine"]], s.fast_mac || "auto")}<span class="hint">Same accuracy, much quicker on Apple chips. Falls back by itself if it can't start.</span></div>` : ""}
    </div>
  </section>
  <section class="section" id="sec-notes"><h2>Notes & AI</h2>
    <div class="field"><label for="template">Default note style</label>${sel("template", Object.entries(st.templates), s.template)}<span class="hint">Lecture adds exam points. Meeting lists decisions. Change it per note any time.</span></div>
    ${chk("auto_improve", s.auto_improve, "Improve the transcript when I stop recording", "Re-listens to the saved audio for a more accurate transcript.", "Takes a few minutes after a long lecture. Notes are written once it finishes. Better with accents.")}
    ${chk("auto_notes", s.auto_notes !== false, "Write notes when I stop recording", "Needs Ollama running.")}
    ${chk("slide_notes", s.slide_notes !== false, "Follow the lecturer's slide order", "Uses the module's slides when it has them.")}
    ${chk("auto_chapters", s.auto_chapters !== false, "Split long recordings into chapters", "Needs the notes AI.")}
    <div class="field"><label for="notes_model">AI model for notes</label><input id="notes_model" type="text" value="${esc(s.notes_model)}" list="ai-installed"><datalist id="ai-installed"></datalist><span class="hint" id="ai-hint">Checking your computer...</span>
      <div class="row"><button class="btn" id="ai-pull" type="button" hidden>Download and use</button></div></div>
    <div data-level="adv"><div class="field"><label for="live_notes_min">Also write notes while recording</label>${sel("live_notes_min", [[0, "Off"], [5, "Every 5 minutes"], [10, "Every 10 minutes"], [15, "Every 15 minutes"]], s.live_notes_min)}<span class="hint">Needs a fast computer.</span></div></div>
  </section>
  <section class="section" id="sec-study"><h2>Study tools</h2>
    <h3>Note styles</h3><p class="hint">The headings the AI writes your notes under. Edit these or add your own.</p><div id="styles"></div><div class="row"><button class="btn" id="st-add" type="button">Add a style</button></div>
    <h3>Saved prompts</h3><p class="hint">Write an instruction once, then run it on a note (More, Study) or a whole module.</p><div id="recipes"></div><div class="row"><button class="btn" id="rc-add" type="button">Add a prompt</button></div>
  </section>
  <section class="section" id="sec-offline"><h2>Offline & downloads</h2>
    <h3>Ready for offline?</h3><p class="hint">Run this on good internet before a trip, so nothing downloads on slow Wi-Fi.</p>
    <div class="row"><button class="btn" id="off-check" type="button">Check now</button><button class="btn btn-primary" id="off-fix" type="button" hidden>Download what's missing</button></div><ul class="files" id="off-out" aria-live="polite"></ul>
    <div data-level="adv"><h3>Backup</h3><div class="field"><label for="backup_dir">Back up my notes to a folder</label><input id="backup_dir" type="text" value="${esc(s.backup_dir || "")}" placeholder="e.g. C:\\Users\\you\\OneDrive\\Backups" autocomplete="off">
      <span class="hint" id="bk-hint">Copies new notes, audio and slides after each recording. Leave empty for off.</span><div class="row" id="bk-sugg"></div>
      <div class="row"><button class="btn" id="bk-now" type="button">Back up now</button></div></div></div>
  </section>
  <section class="section" id="sec-privacy" data-level="adv"><h2>Privacy & data</h2><p>Everything is stored on this computer only. Nothing is uploaded.</p><div class="kv" id="usage"><span>Loading...</span></div>
    <div class="kv">${st.where.map(([l, p]) => `<b>${esc(l)}</b><span>${esc(p)}</span>`).join("")}</div>
    <div class="row"><button class="btn" id="open-data" type="button">Open the notes folder</button></div>
    <div class="row"><button class="btn" id="del-old" type="button">Delete audio older than 30 days</button><span class="hint">Keeps transcripts and notes.</span></div>
    <div class="row"><label class="sr" for="wipe-word">Type DELETE to confirm</label><input class="input" id="wipe-word" style="max-width:12rem" placeholder="Type DELETE"><button class="btn btn-danger" id="wipe" type="button">Delete all notes and recordings</button></div>
    <span class="hint">Can't be undone. Settings and downloaded models stay.</span></section>
  <section class="section" id="sec-advanced" data-level="adv"><h2>Advanced</h2>
    ${chk("tray", s.tray !== false, "Keep an icon in the corner of the screen", "Start and stop recording from the tray or menu bar. Applies next time you open the app.")}
    <h3>Fixes</h3>
    <div class="row"><button class="btn" id="copy-log" type="button">Copy error log</button><span class="hint">Personal details removed first.</span></div>
    <textarea class="input" id="share-out" rows="6" readonly hidden aria-label="Error log"></textarea>
    <div class="row"><button class="btn" id="copy-out" type="button" hidden>Copy again</button></div>
    <div class="row"><button class="btn" id="repair" type="button">Repair the app</button><span class="hint">Reinstalls the app's parts. Your notes aren't touched. Needs internet.</span></div>
    <h3>Move settings</h3>
    <div class="row"><button class="btn" id="save-settings" type="button">Save settings</button><button class="btn" id="export-settings" type="button">Export settings</button><button class="btn" id="import-settings" type="button">Import settings</button><input type="file" id="import-file" accept=".json,application/json" hidden></div>
    <span class="hint">Export to move your choices to another computer. Microphone, model and folders are kept separately for each computer.</span>
  </section>
  <section class="section" id="sec-display"><h2>Display</h2>
    <div class="field"><label for="ui_text">Text size</label>${sel("ui_text", [["normal", "Normal"], ["large", "Large"], ["xlarge", "Extra large"]], s.ui_text || "normal")}</div>
    ${chk("home_ripple", s.home_ripple !== false, "Animated background on the home screen", "A slow glowing pattern behind the Start button. It stops while you record. Turn it off if you want the screen plain or to save battery.")}
    ${chk("ui_contrast", s.ui_contrast, "High contrast", "Darker text and stronger outlines.")}
  </section>
  <section class="section" id="sec-about"><h2>Updates & help</h2><p>Version ${esc(st.version)}</p>
    ${chk("check_updates", s.check_updates !== false, "Look for updates when the app opens", "The only time the app goes online by itself. It sends nothing about you.")}
    <div class="row"><button class="btn" id="chk" type="button">Check for updates</button><button class="btn btn-primary" id="upd2" type="button" ${st.update ? "" : "hidden"}>Update now</button><span class="hint" id="upd-msg"></span></div><div class="row" id="rb-row" hidden><button class="btn" id="rb" type="button">Go back to the previous version</button><span class="hint" id="rb-msg"></span></div>
    <div class="row"><button class="btn" id="cl-btn" type="button" aria-expanded="false">Show all changes</button></div><div id="cl" hidden></div>
    <h3>Help</h3>
    <details><summary>Record Zoom, Teams or videos on a Mac</summary><p>On macOS 14.2 or later, tick Computer audio on the Home page. This is new, so try it before a lecture that matters: record half a minute of a video and check the words appear. If macOS asks whether Terminal may record system audio, choose Allow. If nothing is heard, open System Settings, Privacy & Security, Screen & System Audio Recording, add Terminal under System Audio Recording Only, then quit Terminal and open the app again.</p>
    <p>The older way still works, and older Macs need it: install BlackHole 2ch from existential.audio/blackhole, open Audio MIDI Setup, press +, choose Create Multi-Output Device, tick your speakers and BlackHole 2ch, then pick that device under System Settings, Sound, Output while you record. With BlackHole installed, Home lets you choose which of the two to use.</p></details>
    <details><summary>The notes don't appear</summary><p>Notes need Ollama. Open the Ollama app and leave it running, then press Write notes. First time only: in Terminal or Command Prompt run <code>ollama pull llama3.2:3b</code>.</p></details>
    <details><summary>Keyboard shortcuts</summary><p>Alt+R starts or stops recording. Alt+P pauses or resumes recording. Alt+F flags the moment you just heard. Alt+C opens tiny captions that stay on top of Zoom or a video (Chrome and Edge). Alt+N jumps to your own notes while recording. Alt+/ goes to search. On a Mac, use Option instead of Alt.</p></details>
    <details><summary>The text lags behind the speaker</summary><p>Choose a smaller speech model (base or tiny) under Accuracy & speed, or turn off "Show words as they're spoken". Keeping the microphone close helps more than any setting.</p></details>
    <p class="hint">Only record lectures and meetings where recording is allowed, and tell people on calls.</p>
    <div class="row"><button class="btn" id="quit" type="button">Quit Live Transcriber</button><span class="hint">Closing the window does the same.</span></div></section></div>`;
  document.querySelectorAll("[data-jump]").forEach((b) => b.onclick = () => { const t = $("#sec-" + b.dataset.jump); if (t) { t.scrollIntoView({ block: "start" }); t.querySelector("h2").setAttribute("tabindex", "-1"); t.querySelector("h2").focus({ preventScroll: true }); } });
  const setLevel = (lv) => { $("#settings-page").dataset.level = lv; $("#lv-basic").setAttribute("aria-pressed", lv === "basic"); $("#lv-adv").setAttribute("aria-pressed", lv === "adv"); try { localStorage.setItem("lt-level", lv); } catch (e) { /* private window: just don't remember */ } };
  $("#lv-basic").onclick = () => setLevel("basic"); $("#lv-adv").onclick = () => setLevel("adv");
  { let lv = "basic"; try { lv = localStorage.getItem("lt-level") === "adv" ? "adv" : "basic"; } catch (e) { /* ignore */ } setLevel(lv); }
  const save = (key, getter) => { const el = $("#" + key); el.onchange = async () => { try { const r = await api("/api/settings", { body: { [key]: getter(el) } }); S.state.settings = r.settings; toast("Saved.", "info", 1200); } catch (e) { fail(e); } }; };
  ["language", "notes_model", "whisper_model", "translate_model", "glossary", "template", "accent", "backup_dir", "ui_text"].forEach((k) => save(k, (el) => el.value));
  $("#tray").addEventListener("change", (e) => { if (e.target.checked) ensureExtra("tray").then((ok) => { if (ok) toast("Done. The icon appears next time you open the app.", "info", 6000); else { e.target.checked = false; e.target.dispatchEvent(new Event("change")); } }); });
  $("#auto_separate").addEventListener("change", (e) => { if (e.target.checked) ensureExtra("separate").then((ok) => { if (!ok) { e.target.checked = false; e.target.dispatchEvent(new Event("change")); } }); });
  $("#live_speakers").addEventListener("change", (e) => { if (e.target.checked) ensureExtra("speakers").then((ok) => { if (!ok) { e.target.checked = false; e.target.dispatchEvent(new Event("change")); } }); });
  ["live_speakers", "auto_separate", "live_typing", "translate_to_en", "auto_improve", "auto_notes", "slide_notes", "auto_chapters", "battery_mode", "tray", "reduce_noise", "ui_contrast", "home_ripple", "check_updates"].forEach((k) => save(k, (el) => el.checked));
  save("live_notes_min", (el) => +el.value);
  $("#save-settings").onclick = () => api("/api/settings/save", { body: {} }).then(() => toast("Settings saved for this computer.")).catch(fail);
  $("#export-settings").onclick = () => api("/api/settings/export").then((d) => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })); a.download = "live-transcriber-settings.json"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); toast("Settings exported."); }).catch(fail);
  $("#import-settings").onclick = () => $("#import-file").click();
  $("#import-file").onchange = async (e) => { const f = e.target.files[0]; if (!f) return; try { const r = await api("/api/settings/import", { body: JSON.parse(await f.text()) }); S.state.settings = r.settings; toast(`Imported ${r.applied} settings.`); settingsView(); } catch (x) { fail(new Error("That doesn't look like a settings file from this app.")); } };
  const refreshStyles = (list) => {  // every style picker in the app follows what was just saved
    S.state.templates = Object.fromEntries(list.map((t) => [t.id, t.name]));
    const sel = $("#template"); if (sel) sel.innerHTML = list.map((t) => `<option value="${esc(t.id)}" ${t.id === S.state.settings.template ? "selected" : ""}>${esc(t.name)}</option>`).join("");
  };
  api("/api/prompts").then((r) => {
    let tpl = r.templates;
    const text = (x) => Array.isArray(x.sections) ? x.sections.join("\n") : x.sections;
    const canDel = (x) => x.id && (!x.builtin || x.edited);
    const drawStyles = () => {
      $("#styles").innerHTML = tpl.map((x, i) => `<details class="recipe-row"><summary>${esc(x.name || "New style")}</summary><div class="recipe" data-i="${i}"><div class="field"><label for="sn${i}">Style name</label><input id="sn${i}" data-f="name" type="text" maxlength="80" value="${esc(x.name)}"></div>
        <div class="field"><label for="ss${i}">Headings, one per line</label><textarea id="ss${i}" data-f="sections" rows="6" placeholder="For example:&#10;Summary (2-4 sentences)&#10;Key points&#10;Questions to follow up">${esc(text(x))}</textarea><span class="hint">The notes get one heading per line, in this order. A hint in brackets, like (2-4 sentences), tells the AI how to fill it.</span></div>
        <div class="row" data-undo ${canDel(x) ? "" : "hidden"}><button class="btn-text quiet" data-del type="button">${x.builtin ? "Put back the original" : "Delete this style"}</button></div></div></details>`).join("");
      document.querySelectorAll("#styles .recipe").forEach((box) => {
        const x = tpl[+box.dataset.i];
        const save = () => { if (!x.name.trim() || !text(x).trim()) return;
          api("/api/prompts/templates", { body: { id: x.id, name: x.name, sections: text(x) } }).then((o) => { x.id = o.id; x.edited = !!x.builtin; box.querySelector("[data-undo]").hidden = !canDel(x); refreshStyles(o.templates); toast("Saved.", "info", 1200); }).catch(fail); };
        box.querySelectorAll("[data-f]").forEach((f) => f.onchange = () => { x[f.dataset.f] = f.value; box.parentElement.querySelector("summary").textContent = x.name || "New style"; save(); });
        box.querySelector("[data-del]").onclick = () => api(`/api/prompts/templates/${encodeURIComponent(x.id)}`, { method: "DELETE" }).then((o) => { tpl = o.templates; refreshStyles(tpl); drawStyles(); }).catch(fail);
      });
    };
    drawStyles();
    $("#st-add").onclick = () => { tpl.push({ id: "", name: "", sections: "", builtin: false, edited: false }); drawStyles(); const row = $("#styles").lastElementChild; row.open = true; row.querySelector("input").focus(); };
  }).catch(() => {});
  api("/api/prompts").then((r) => {
    let rec = r.recipes;
    const save = () => { const ok = rec.filter((x) => x.name.trim() && x.prompt.trim()); api("/api/prompts/recipes", { body: { recipes: ok } }).then((o) => { ok.forEach((x, i) => { if (o.recipes[i]) x.id = o.recipes[i].id; }); toast("Saved.", "info", 1200); }).catch(fail); };
    const draw = () => {
      $("#recipes").innerHTML = rec.map((x, i) => `<details class="recipe-row"><summary>${esc(x.name || "New prompt")}</summary><div class="recipe" data-i="${i}"><div class="field"><label for="rn${i}">Name</label><input id="rn${i}" data-f="name" type="text" maxlength="80" value="${esc(x.name)}"></div>
        <div class="field"><label for="rp${i}">What to do</label><textarea id="rp${i}" data-f="prompt" maxlength="4000" placeholder="For example: List every formula and give one line on when to use it.">${esc(x.prompt)}</textarea></div>
        <div class="row"><button class="btn-text quiet" data-del type="button">Delete this prompt</button></div></div></details>`).join("") || `<p class="hint">No saved prompts yet.</p>`;
      document.querySelectorAll("#recipes .recipe").forEach((box) => {
        const x = rec[+box.dataset.i];
        box.querySelectorAll("[data-f]").forEach((f) => f.onchange = () => { x[f.dataset.f] = f.value; box.parentElement.querySelector("summary").textContent = x.name || "New prompt"; save(); });
        box.querySelector("[data-del]").onclick = () => { rec.splice(+box.dataset.i, 1); draw(); save(); };
      });
    };
    draw();
    $("#rc-add").onclick = () => { rec.push({ id: "", name: "", prompt: "" }); draw(); const row = $("#recipes").lastElementChild; row.open = true; row.querySelector("input").focus(); };
  }).catch(() => {});
  const mb = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB";
  const usage = () => api("/api/storage").then((u) => { $("#usage").innerHTML = `<b>Audio recordings</b><span>${mb(u.audio)}</span><b>Transcripts and notes</b><span>${mb(u.text)}</span><b>Course materials</b><span>${mb(u.materials)}</span><b>Notes saved</b><span>${u.notes}</span>`; }).catch(() => {});
  usage();
  $("#del-old").onclick = () => api("/api/storage/delete-audio", { body: { days: 30 } }).then((r) => { toast(`Freed ${mb(r.freed)}.`); usage(); }).catch(fail);
  $("#wipe").onclick = () => api("/api/wipe", { body: { confirm: $("#wipe-word").value.trim() } }).then(() => { toast("Everything deleted."); $("#wipe-word").value = ""; usage(); loadSessions(); }).catch(fail);
  const offCheck = async () => { const b = $("#off-check"), o = $("#off-out"); b.disabled = true; o.innerHTML = `<li class="hint">Checking...</li>`;
    try { const r = await api("/api/offline"); const need = r.rows.filter((x) => x.need && !x.ok && x.fixable);
      o.innerHTML = r.rows.map((x) => `<li><span><strong>${x.ok ? "Ready" : x.need ? "Missing" : "Not downloaded"}:</strong> ${esc(x.label)}${x.need ? "" : " (optional)"}${x.size && !x.ok ? ` (about ${esc(x.size)})` : ""}${x.note ? `. ${esc(x.note)}` : ""}</span>${!x.ok && x.fixable ? `<button class="btn-text" data-off="${esc(x.key)}" type="button">Download</button>` : ""}</li>`).join("") +
        `<li class="hint">${r.rows.some((x) => x.need && !x.ok) ? "Something you use is missing." : "Everything you use is on this computer."} Optional items are only needed if you turn that feature on.</li>`;
      $("#off-fix").hidden = !need.length;
      document.querySelectorAll("#off-out [data-off]").forEach((x) => x.onclick = () => { x.disabled = true; api("/api/offline/fix", { body: { keys: [x.dataset.off] } }).catch((e) => { fail(e); x.disabled = false; }); });
    } catch (e) { o.innerHTML = ""; fail(e); } b.disabled = false; };
  $("#off-check").onclick = offCheck; S.onOffline = offCheck;
  $("#off-fix").onclick = () => { $("#off-fix").disabled = true; api("/api/offline/fix", { body: {} }).then(() => toast("Downloading. You can keep using the app.", "info", 5000)).catch(fail).finally(() => { $("#off-fix").disabled = false; }); };
  $("#selftest").onclick = async () => { const b = $("#selftest"), o = $("#selftest-out"); b.disabled = true; o.innerHTML = `<li class="hint">Checking... the speed test can take a minute the first time.</li>`;
    try { const r = await api("/api/selftest", { body: {} }); o.innerHTML = r.results.map((x) => `<li><span><strong>${esc(x.name)}:</strong> ${x.ok ? "OK" : "Needs attention"}. ${esc(x.text)}</span></li>`).join(""); } catch (e) { o.innerHTML = ""; fail(e); } b.disabled = false; };
  applyDisplay(s);
  ["ui_text"].forEach((k) => { $("#" + k).addEventListener("change", (e) => applyDisplay({ ...S.state.settings, [k]: e.target.value })); });
  $("#ui_contrast").addEventListener("change", (e) => applyDisplay({ ...S.state.settings, ui_contrast: e.target.checked }));
  api("/api/ai").then((a) => {
    $("#ai-installed").innerHTML = a.installed.map((m) => `<option value="${esc(m)}">`).join("");
    const have = a.installed.some((m) => m === a.recommended || m.split(":")[0] === a.recommended);
    $("#ai-hint").textContent = !a.running ? "Ollama isn't running. Open the Ollama app to see and download models." : `This computer has about ${a.ram || "?"} GB of memory. Best fit: ${a.recommended}${have ? " (already downloaded)." : "."}`;
    if (a.running && !have) { const b = $("#ai-pull"); b.hidden = false; b.textContent = `Download ${a.recommended} and use it`; b.onclick = () => api("/api/ai/pull", { body: { model: a.recommended } }).then(() => { b.disabled = true; toast("Downloading. This can take several minutes. You can keep using the app.", "info", 6000); }).catch(fail); }
  }).catch(() => {});
  api("/api/backup/folders").then((r) => { $("#bk-sugg").innerHTML = r.folders.map((f) => `<button class="btn-text" data-f="${esc(f)}" type="button">Use ${esc(f)}</button>`).join(""); document.querySelectorAll("#bk-sugg [data-f]").forEach((b) => b.onclick = () => { $("#backup_dir").value = b.dataset.f; $("#backup_dir").dispatchEvent(new Event("change")); }); }).catch(() => {});
  $("#bk-now").onclick = () => api("/api/backup", { body: {} }).then(() => toast("Backing up...", "info", 2000)).catch(fail);
  $("#open-data").onclick = () => api("/api/open-data-folder", { body: {} }).catch(fail);
  $("#quit").onclick = () => api("/api/quit", { body: {} }).then(() => { document.body.innerHTML = `<p style="padding:40px;font:16px system-ui">Live Transcriber has quit. You can close this window.</p>`; }).catch(fail);
  $("#cl-btn").onclick = async () => {
    const box = $("#cl"), open = box.hidden;
    if (open && !box.innerHTML) { try { box.innerHTML = (await api("/api/changelog")).releases.map((r) => `<p><strong>${esc(r.v)}</strong></p><ul>${r.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`).join(""); } catch (e) { return fail(e); } }
    box.hidden = !open; $("#cl-btn").textContent = open ? "Hide changes" : "Show all changes"; $("#cl-btn").setAttribute("aria-expanded", String(open));
  };
  $("#chk").onclick = async () => { $("#upd-msg").textContent = "Checking..."; try { const r = await api("/api/update/check", { body: {} }); S.state.update = r.newer ? r.version : null; paintBanner(); $("#upd-msg").textContent = r.newer ? `Version ${r.version} is ready.` : "You're up to date."; $("#upd2").hidden = !r.newer; } catch (e) { $("#upd-msg").textContent = e.message; } };
  $("#upd2").onclick = applyUpdate;
  const gpuInfo = () => api("/api/gpu").then((g) => { $("#gpu-sum").textContent = g.summary; $("#gpu-install").hidden = !g.can_install; $("#gpu-remove").hidden = !g.installed; }).catch(() => {});
  gpuInfo(); S.onGpu = gpuInfo;
  const gpuGo = (path, btn) => { btn.disabled = true; api(path, { body: {} }).catch((e) => { fail(e); btn.disabled = false; }); };
  $("#gpu-install").onclick = () => gpuGo("/api/gpu/install", $("#gpu-install"));
  $("#gpu-remove").onclick = () => gpuGo("/api/gpu/remove", $("#gpu-remove"));
  const shown = (text) => { const o = $("#share-out"); o.value = text; o.hidden = false; $("#copy-out").hidden = false; };
  const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast("Copied. Paste it into a message.", "info", 3000); } catch { toast("Couldn't copy. Select the text and copy it yourself.", "error"); } };
  save("use_gpu", (el) => el.value);
  if ($("#fast_mac")) save("fast_mac", (el) => el.value);
  $("#copy-out").onclick = () => copy($("#share-out").value);
  $("#copy-log").onclick = async () => { try { const r = await api("/api/errorlog"); shown(r.text); copy(r.text); } catch (e) { fail(e); } };
  $("#repair").onclick = () => { $("#repair").disabled = true; api("/api/repair", { body: {} }).catch((e) => { fail(e); $("#repair").disabled = false; }); };
  S.onRepair = () => { const b = $("#repair"); if (b) b.disabled = false; };
  api("/api/update/rollback").then((r) => { if (r.version) { $("#rb-row").hidden = false; $("#rb").textContent = `Go back to version ${r.version}`; } }).catch(() => {});
  $("#rb").onclick = () => api("/api/update/rollback", { body: {} }).then((r) => { $("#rb-msg").textContent = `Went back to ${r.version}. Press Restart now at the top.`; $("#rb").disabled = true; loadState(); }).catch(fail);
}

/* ---------- keyboard shortcuts: Alt+R record/stop, Alt+P pause/resume, Alt+F flag, Alt+C captions, Alt+N your notes, Alt+/ search (Option on a Mac) */
document.addEventListener("keydown", (e) => {
  if (!e.altKey || e.ctrlKey || e.metaKey) return;
  if (e.code === "KeyR") { e.preventDefault(); const stop = $("#stop"), go = $("#go"); if (stop) stop.click(); else if (go) go.click(); else if (S.recordingId) location.hash = "#/n/" + S.recordingId; else { location.hash = "#/"; setTimeout(() => { const g = $("#go"); if (g) g.click(); }, 150); } }
  else if (e.code === "KeyC" && S.recordingId) { e.preventDefault(); toggleCaptions(); }
  else if (e.code === "KeyP" && S.recordingId) { e.preventDefault(); togglePause(); }
  else if (e.code === "KeyF" && S.recordingId) { e.preventDefault(); flagNow(); }
  else if (e.code === "KeyN" && S.N && S.N.data.live) { e.preventDefault(); selectTab("notes").then(() => { const m = $("#mine"); if (m) m.focus(); }); }
  else if (e.code === "Slash") { e.preventDefault(); $("#search").focus(); }
});

/* ---------- start */
$("#mod-filter").addEventListener("change", (e) => { S.module = e.target.value; paintRail(); });
$("#search").addEventListener("input", debounce(async (e) => {
  S.query = e.target.value.trim(); S.hits = null;
  if (S.query.length >= 3) { try { S.hits = (await api("/api/search?q=" + encodeURIComponent(S.query))).hits; } catch (err) { /* fall back to title filter */ } }
  paintRail();
}, 250));
$("#menu-btn").onclick = () => document.body.classList.add("nav-open");
$("#rail-close").onclick = $("#scrim").onclick = () => document.body.classList.remove("nav-open");
$("#rail-new").addEventListener("click", () => document.body.classList.remove("nav-open"));
connect();
loadState().then(() => { if (S.state.settings.check_updates !== false) return api("/api/update/check", { body: {} }).then(loadState); }).catch(() => {});
