/* If the window's own script doesn't get going (a bad update), say so and offer the way back instead of a blank screen.
   Loaded before app.js, and kept small and plain on purpose: it has to work when app.js doesn't. */
(function () {
  "use strict";
  var box, msg, timer;
  function ready() { return window.ltReady === true; }
  function soon() { setTimeout(show, 3000); }  // an error while starting up: don't make them wait
  window.addEventListener("error", soon);
  window.addEventListener("unhandledrejection", soon);
  setTimeout(show, 20000);  // nothing broke out loud, but it still hasn't appeared

  function get(path, post) {
    var o = post ? { method: "POST", body: "{}", headers: { "Content-Type": "application/json" } } : { cache: "no-store" };
    return fetch(path, o).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || "Something went wrong."); return j; });
    });
  }
  function button(text, cls, go) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn " + cls; b.textContent = text; b.onclick = go;
    box.appendChild(b);
    return b;
  }
  function stuck(e) { msg.textContent = (e && e.message ? e.message + " " : "") + "Close this window and open Live Transcriber again."; }
  function restart() {
    msg.textContent = "Restarting. This page comes back by itself in a few seconds.";
    get("/api/ping").then(function (p) {
      return get("/api/restart", true).then(function () {
        var t0 = Date.now();
        (function wait() {
          setTimeout(function () {
            get("/api/ping").then(function (q) { if (q.pid !== p.pid) location.reload(); else if (Date.now() - t0 < 90000) wait(); else stuck(); })
              .catch(function () { if (Date.now() - t0 < 90000) wait(); else stuck(); });
          }, 1500);
        })();
      });
    }).catch(stuck);
  }

  function show() {
    if (box || ready()) return;
    try { new EventSource("/api/events"); } catch (e) { /* only keeps the app from quitting while this is on screen */ }
    box = document.createElement("div");
    box.className = "banner"; box.setAttribute("role", "alert");
    msg = document.createElement("span");
    msg.textContent = "Live Transcriber didn't load properly. Your recordings and notes are safe.";
    box.appendChild(msg);
    var main = document.getElementById("main") || document.body;
    main.insertBefore(box, main.firstChild);
    get("/api/state").catch(function () { return null; }).then(function (s) {  // the bad update may be in the app behind the window
      if (s && s.version !== s.running_version) button("Restart now", "btn-primary", restart);  // updated, but not restarted yet
      return get("/api/update/rollback").then(function (r) {
        if (r.version) button("Go back to version " + r.version, !s || s.version === s.running_version ? "btn-primary" : "", function () {
          msg.textContent = "Going back to version " + r.version + "...";
          get("/api/update/rollback", true).then(restart).catch(stuck);
        });
      });
    }).catch(function () {}).then(function () { button("Try again", "", function () { location.reload(); }); });
    timer = setInterval(function () { if (ready()) { box.remove(); box = null; clearInterval(timer); } }, 1000);  // it was only slow
  }
})();
