(() => {
  const base = location.pathname.replace(/\/+$/, "");
  const $ = (id) => document.getElementById(id);
  let recording = false, stream, ctx, node, src, wake, timer, sendChain = Promise.resolve(), pcm = [], pos = 0, acc = 0, cnt = 0, failures = 0, queued = 0;
  const MAX_QUEUE = 45;   // seconds of sound waiting to be sent; past this the link is dead, and older sound would arrive too late to matter
  const LOST = "Lost touch with the computer. Check that both are on the same Wi-Fi.";

  // Every request has a time limit: a link that stalls without failing would otherwise hold all later sound (and the Stop button) behind it.
  const post = async (path, body, raw, ms = 8000) => {
    const ac = new AbortController(), t = setTimeout(() => ac.abort(), ms);
    try {
      const r = await fetch(base + path, { method: "POST", credentials: "same-origin", signal: ac.signal, body: raw || JSON.stringify(body || {}), headers: raw ? { "Content-Type": "application/octet-stream" } : { "Content-Type": "application/json" } });
      let j = {}; try { j = await r.json(); } catch (e) { /* no body */ }
      if (!r.ok) throw new Error(j.error || "The computer didn't accept that.");
      return j;
    } catch (e) {
      throw e.name === "AbortError" ? new Error("The computer didn't answer. Check that both are on the same Wi-Fi.") : e;
    } finally { clearTimeout(t); }
  };
  const say = (t) => { $("status").textContent = t; };
  const fail = (t) => { $("err").textContent = t || ""; };

  function send(force) {
    if (pcm.length < (force ? 1 : 16000)) return;
    const chunk = new Int16Array(pcm.splice(0, pcm.length));
    if (queued >= MAX_QUEUE) { fail(LOST); return; }   // the backlog is full: drop this second instead of growing without end
    queued++;
    sendChain = sendChain.then(() => post("/audio", null, chunk.buffer, 5000)).then(() => { failures = 0; fail(""); }).catch(() => {
      failures++; if (failures >= 2) fail(LOST);
    }).then(() => { queued--; });
    return sendChain;
  }

  function onAudio(e) {
    if (!recording) return;   // before the computer has said yes, there is nowhere to send it
    const f = e.inputBuffer.getChannelData(0), ratio = ctx.sampleRate / 16000;
    let sum = 0;
    for (let i = 0; i < f.length; i++) {
      const v = f[i]; sum += v * v; acc += v; cnt++; pos += 1;
      if (pos >= ratio) { const m = Math.max(-1, Math.min(1, acc / cnt)); pcm.push(m < 0 ? m * 32768 : m * 32767); acc = 0; cnt = 0; pos -= ratio; }
    }
    $("level").style.width = Math.min(100, Math.sqrt(sum / f.length) * 800) + "%";
    send(false);
  }

  // The screen lock is let go whenever the page is hidden (another app, a call). Ask again when it is back, or the phone locks mid-lecture.
  const keepAwake = async () => { try { wake = await navigator.wakeLock.request("screen"); } catch (e) { /* not available, or the phone said no */ } };
  document.addEventListener("visibilitychange", () => { if (recording && document.visibilityState === "visible") keepAwake(); });

  async function begin() {
    fail(""); $("go").disabled = true; say("Starting...");
    let told = false;
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("This page isn't allowed to use the microphone. Open the link from the QR code again and accept the security warning.");
      ctx = new (window.AudioContext || window.webkitAudioContext)(); const ready = ctx.resume();   // made right here in the tap: an iPhone only lets sound start from one
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
      await ready;
      src = ctx.createMediaStreamSource(stream);
      node = ctx.createScriptProcessor(4096, 1, 1);
      node.onaudioprocess = onAudio;
      const mute = ctx.createGain(); mute.gain.value = 0;
      src.connect(node); node.connect(mute); mute.connect(ctx.destination);
      await post("/record", { action: "start" }); told = true;   // last, so a failure above never leaves the computer recording
      recording = true; pcm = []; pos = acc = cnt = 0;
      $("go").classList.add("stop"); $("go-label").textContent = "Stop recording"; say("Recording...");
      keepAwake();
    } catch (e) {
      if (stream) stream.getTracks().forEach((t) => t.stop());
      try { ctx && ctx.close(); } catch (x) { /* ignore */ }
      if (told) post("/record", { action: "stop" }, null, 6000).catch(() => {});
      recording = false;
      fail(e.name === "NotAllowedError" ? "The microphone is blocked. Allow it for this page in your browser settings, then try again." : e.message);
      say("Ready.");
    }
    $("go").disabled = false;
  }

  async function finish(tellComputer) {
    if (!recording) return;
    recording = false; $("go").disabled = true;
    try { node.disconnect(); src.disconnect(); } catch (e) { /* already gone */ }
    stream.getTracks().forEach((t) => t.stop());
    try { ctx.close(); } catch (e) { /* ignore */ }
    try { wake && wake.release(); } catch (e) { /* ignore */ }
    send(true); await Promise.race([sendChain, new Promise((r) => setTimeout(r, 4000))]);   // a dead link must not hold the Stop button
    if (tellComputer) { try { await post("/record", { action: "stop" }, null, 6000); } catch (e) { fail(e.message); } }
    $("go").classList.remove("stop"); $("go-label").textContent = "Start recording"; $("level").style.width = "0";
    say(tellComputer ? "Saved. The notes are being written on the computer." : "The computer stopped the recording.");
    $("go").disabled = false;
  }

  $("go").onclick = () => (recording ? finish(true) : begin());

  async function poll() {
    try {
      const r = await fetch(base + "/state", { credentials: "same-origin" });
      if (r.ok) {
        const s = await r.json();
        if (recording && s.ended) finish(false);
        if (recording && s.status) say(s.status);
        const box = $("lines");
        if (s.recording || s.lines.length) {
          box.replaceChildren(...s.lines.map((t) => { const p = document.createElement("p"); p.textContent = t; return p; }));
          if (s.partial) { const p = document.createElement("p"); p.className = "part"; p.textContent = s.partial; box.append(p); }
        }
      }
    } catch (e) { /* offline for a moment */ }
    timer = setTimeout(poll, 1500);
  }
  poll();
  addEventListener("pagehide", () => { if (recording) fail("Keep this page open while recording."); });
})();
