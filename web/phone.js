(() => {
  const base = location.pathname.replace(/\/+$/, "");
  const $ = (id) => document.getElementById(id);
  let recording = false, stream, ctx, node, src, wake, timer, sendChain = Promise.resolve(), pcm = [], pos = 0, acc = 0, cnt = 0, failures = 0;

  const post = async (path, body, raw) => {
    const r = await fetch(base + path, { method: "POST", credentials: "same-origin", body: raw || JSON.stringify(body || {}), headers: raw ? { "Content-Type": "application/octet-stream" } : { "Content-Type": "application/json" } });
    let j = {}; try { j = await r.json(); } catch (e) { /* no body */ }
    if (!r.ok) throw new Error(j.error || "The computer didn't accept that.");
    return j;
  };
  const say = (t) => { $("status").textContent = t; };
  const fail = (t) => { $("err").textContent = t || ""; };

  function send(force) {
    if (pcm.length < (force ? 1 : 16000)) return;
    const chunk = new Int16Array(pcm.splice(0, pcm.length));
    sendChain = sendChain.then(() => post("/audio", null, chunk.buffer)).then(() => { failures = 0; fail(""); }).catch(() => {
      failures++; if (failures >= 3) fail("Lost touch with the computer. Check that both are on the same Wi-Fi.");
    });
    return sendChain;
  }

  function onAudio(e) {
    const f = e.inputBuffer.getChannelData(0), ratio = ctx.sampleRate / 16000;
    let sum = 0;
    for (let i = 0; i < f.length; i++) {
      const v = f[i]; sum += v * v; acc += v; cnt++; pos += 1;
      if (pos >= ratio) { const m = Math.max(-1, Math.min(1, acc / cnt)); pcm.push(m < 0 ? m * 32768 : m * 32767); acc = 0; cnt = 0; pos -= ratio; }
    }
    $("level").style.width = Math.min(100, Math.sqrt(sum / f.length) * 800) + "%";
    send(false);
  }

  async function begin() {
    fail(""); $("go").disabled = true; say("Starting...");
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("This page isn't allowed to use the microphone. Open the link from the QR code again and accept the security warning.");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
      await post("/record", { action: "start" });
      ctx = new (window.AudioContext || window.webkitAudioContext)(); await ctx.resume();
      src = ctx.createMediaStreamSource(stream);
      node = ctx.createScriptProcessor(4096, 1, 1);
      node.onaudioprocess = onAudio;
      const mute = ctx.createGain(); mute.gain.value = 0;
      src.connect(node); node.connect(mute); mute.connect(ctx.destination);
      try { wake = await navigator.wakeLock.request("screen"); } catch (e) { /* not available */ }
      recording = true; pcm = []; pos = acc = cnt = 0;
      $("go").classList.add("stop"); $("go-label").textContent = "Stop recording"; say("Recording...");
    } catch (e) {
      if (stream) stream.getTracks().forEach((t) => t.stop());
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
    send(true); await sendChain;
    if (tellComputer) { try { await post("/record", { action: "stop" }); } catch (e) { fail(e.message); } }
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
