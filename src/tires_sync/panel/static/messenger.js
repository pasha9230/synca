// «Чаты → Точки / Клиенты B2B» и окно «Офис» у точки и B2B-клиента (routes_messenger, макет 4): новые сообщения приходят сами (раз в
// N секунд, пока вкладка видна), отправка без перезагрузки, быстрые ответы. Без JS всё работает обычными ссылками и формами.
// B2B-клиент (data-msgr-sound, владелец 18.12): окно «?chat=1» и значок «Офис» обновляются сами, новое сообщение офиса — короткий
// звук (WebAudio, без файлов), если окно чата закрыто или вкладка не в фокусе; в фоне — раз в 30 с. Браузер может молчать до первого клика.
(function () {
  "use strict";
  var FAR = 2147483647, HIDDEN_EVERY = 30000, title = document.title, audio = null, gone = false;

  function wake() {                             // the browsers let a sound only after the person's click or key on the page
    try {
      if (!audio) { var Ctx = window.AudioContext || window.webkitAudioContext; if (!Ctx) return; audio = new Ctx(); }
      if (audio.state === "suspended") audio.resume().catch(function () {});
    } catch (e) { audio = null; }
  }
  function beep() {                             // two short soft tones; silent when the browser has not let the sound yet
    if (document.hidden) document.title = "● " + title;
    if (!audio || audio.state !== "running") return;
    try {
      var t = audio.currentTime, osc = audio.createOscillator(), vol = audio.createGain();
      osc.type = "sine"; osc.frequency.setValueAtTime(880, t); osc.frequency.setValueAtTime(660, t + 0.13);
      vol.gain.setValueAtTime(0.0001, t); vol.gain.exponentialRampToValueAtTime(0.18, t + 0.02); vol.gain.exponentialRampToValueAtTime(0.0001, t + 0.32);
      osc.connect(vol); vol.connect(audio.destination); osc.start(t); osc.stop(t + 0.34);
    } catch (e) { /* no sound: the message is there all the same */ }
  }
  if (document.querySelector("[data-msgr-sound]")) {
    ["pointerdown", "keydown"].forEach(function (k) { document.addEventListener(k, wake, {capture: true, passive: true}); });
    document.addEventListener("visibilitychange", function () { if (!document.hidden) document.title = title; });
  }
  function due(sound, at) {                     // a look now? visible — yes; hidden — the client's only, once in HIDDEN_EVERY
    return !gone && !window.tiresSignedOut && (!document.hidden || (sound && Date.now() - at >= HIDDEN_EVERY));
  }

  function nearBottom(list) { return list.scrollHeight - list.scrollTop - list.clientHeight < 120; }
  function toBottom(list) { list.scrollTop = list.scrollHeight; }

  var timers = [];
  function stopAll() { gone = true; timers.forEach(function (id) { clearInterval(id); }); }
  function getJSON(url) {
    return fetch(url, {credentials: "same-origin", headers: {"Accept": "application/json"}})
      .then(function (r) {
        if (r.redirected || r.status === 401 || r.status === 403) stopAll();       // signed out: no more looks until a reload
        if (r.redirected) window.tiresSignedOut = true;
        if (!r.ok || r.redirected) throw new Error(r.status);
        return r.json();
      });
  }

  function counts(data) {                       // the office: the digits of the tabs and of the dialogs
    if (!data.counts) return;
    document.querySelectorAll("[data-msgr-count]").forEach(function (m) {
      var n = data.counts[m.getAttribute("data-msgr-count")] || 0; m.textContent = n; m.hidden = !n;
    });
  }

  // one open dialog: returns a function that stops it
  function start(box) {
    var base = box.getAttribute("data-msgr"), list = box.querySelector("[data-msgs]");
    var last = Number(box.getAttribute("data-last")) || 0, every = (Number(box.getAttribute("data-every")) || 5) * 1000, busy = false;
    var sound = box.hasAttribute("data-msgr-sound"), at = 0;
    toBottom(list);
    function pull() {
      if (busy || !due(sound, at)) return Promise.resolve();
      busy = true; at = Date.now();
      var seen = document.hidden || (sound && !document.hasFocus()) ? "0" : "1";      // the client: read only what is in front of the person
      var stay = nearBottom(list), heard = false;
      return getJSON(base + "/messages?after=" + last + "&seen=" + seen).then(function (data) {
        if (data.last && data.last > last) {
          var empty = list.querySelector("[data-no-msgs]");
          if (empty) empty.remove();
          var tmp = document.createElement("div");
          tmp.innerHTML = data.html;
          Array.prototype.slice.call(tmp.children).forEach(function (node) {
            if (document.getElementById(node.id)) return;
            list.appendChild(node);
            if (node.classList.contains("mg-msg") && !node.classList.contains("is-mine")) heard = true;
          });
          last = data.last;
          if (stay) toBottom(list);
          if (sound && heard && (document.hidden || !document.hasFocus())) beep();     // once per look with the new ones
        }
        counts(data);
        if (data.seen) {                          // the office: «✓✓» of its messages the other side has read
          list.querySelectorAll(".mg-msg.is-mine").forEach(function (m) {
            var meta = m.querySelector(".mg-meta");
            if (Number(m.getAttribute("data-msg")) <= data.seen && meta && !meta.querySelector(".mg-read")) {
              var r = document.createElement("span"); r.className = "mg-read"; r.title = "Прочитано"; r.textContent = " ✓✓"; meta.appendChild(r);
            }
          });
        }
      }).catch(function () { /* no connection: the next look tries again */ }).then(function () { busy = false; });
    }
    var timer = setInterval(pull, every);
    timers.push(timer);
    var onVisible = function () { if (!document.hidden) pull(); };
    document.addEventListener("visibilitychange", onVisible);
    if (sound) window.addEventListener("focus", onVisible);                 // back to the window: the new ones are read now

    var form = box.querySelector("[data-msgr-send]");
    if (form && window.FormData) {
      var field = form.querySelector("textarea"), file = form.querySelector("[data-msgr-file]"), fileName = form.querySelector("[data-file-name]");
      var error = form.querySelector("[data-send-error]"), sending = false, quick = "";
      if (file) file.addEventListener("change", function () { fileName.textContent = file.files.length ? file.files[0].name : ""; });
      field.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : form.submit(); }
      });
      form.querySelectorAll("[data-quick]").forEach(function (b) { b.addEventListener("click", function () { quick = b.value; }); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        if (sending) return;
        var body = new FormData(form);
        body.delete("quick");
        if (quick) body.set("quick", quick);
        quick = "";
        if (!body.get("quick") && !field.value.trim() && !(file && file.files.length) && !String(body.get("order") || "").trim()) { field.focus(); return; }
        sending = true; error.hidden = true;
        fetch(form.action, {method: "POST", body: body, credentials: "same-origin", headers: {"X-Requested-With": "fetch", "Accept": "application/json"}})
          .then(function (r) { return r.json().catch(function () { return {ok: false, error: r.redirected ? "Не отправлено, вход завершён: обновите страницу и войдите снова." : "Не отправлено: обновите страницу."}; }); })
          .then(function (data) {
            if (!data.ok) { error.textContent = data.error || "Не отправлено."; error.hidden = false; return; }
            form.reset(); if (fileName) fileName.textContent = "";
            var after = function () { return busy ? new Promise(function (ok) { setTimeout(ok, 200); }).then(after) : pull(); };
            return after().then(function () { toBottom(list); });
          })
          .catch(function () { error.textContent = "Нет связи с панелью: сообщение не отправлено."; error.hidden = false; })
          .then(function () { sending = false; field.focus(); });
      });
    }
    return function () { clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); window.removeEventListener("focus", onVisible); };
  }

  // the page of a dialog (the office's, the point's, the client's) or the client's window «?chat=1» drawn by the server
  var page = document.querySelector(".page [data-msgr], #mg-chat [data-msgr]");
  if (page && window.fetch) start(page);

  // the client's icon (a link «?chat=1»): the digit of the unread and the sound while the window is closed
  var link = document.querySelector("[data-msgr-link]");
  if (link && !page && window.fetch && link.querySelector("[data-msgr-n]")) {
    var linkBase = link.getAttribute("data-msgr-link"), n = link.querySelector("[data-msgr-n]"), seenN = Number(n.textContent) || 0, linkAt = 0;
    var watch = function () {
      if (!due(true, linkAt)) return;
      linkAt = Date.now();
      getJSON(linkBase + "/messages?after=" + FAR).then(function (data) {
        var now = Number(data.unread) || 0;
        n.textContent = now; n.hidden = !now;
        link.setAttribute("aria-label", "Чат с офисом" + (now ? ": непрочитанных " + now : ""));
        if (now > seenN) beep();
        seenN = now;
      }).catch(function () { /* the next look */ });
    };
    timers.push(setInterval(watch, (Number(link.getAttribute("data-every")) || 5) * 2000));
    document.addEventListener("visibilitychange", function () { if (!document.hidden) watch(); });
  }

  // the icon at the bottom left: the digit of the unread, the window
  var dock = document.querySelector("[data-msgr-dock]"), pop = document.querySelector("[data-msgr-pop]");
  if (!dock || !pop || !window.fetch || !window.DOMParser) return;
  var base = dock.getAttribute("data-msgr-dock"), mark = dock.querySelector("[data-msgr-n]"), holder = pop.querySelector("[data-msgr-body]");
  var stop = null, every = (Number(dock.getAttribute("data-every")) || 5) * 1000;
  function digit(n) { mark.textContent = n; mark.hidden = !n; }
  function look() {
    if (gone || window.tiresSignedOut || document.hidden || !pop.hidden) return;
    getJSON(base + "/messages?after=" + FAR).then(function (data) { digit(data.unread || 0); }).catch(function () { /* the next look */ });
  }
  timers.push(setInterval(look, every * 3));
  function close() { pop.hidden = true; dock.setAttribute("aria-expanded", "false"); if (stop) { stop(); stop = null; } look(); }
  dock.addEventListener("click", function (e) {
    e.preventDefault();
    if (!pop.hidden) { close(); return; }
    pop.hidden = false; dock.setAttribute("aria-expanded", "true");
    fetch(base, {credentials: "same-origin"}).then(function (r) { if (!r.ok || r.redirected) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        var box = new DOMParser().parseFromString(html, "text/html").querySelector("[data-msgr]");
        if (!box) throw new Error("no box");
        holder.textContent = "";
        holder.appendChild(document.importNode(box, true));
        digit(0);
        stop = start(holder.querySelector("[data-msgr]"));
        var area = holder.querySelector("textarea");
        if (area) area.focus();
      })
      .catch(function () { window.location.href = base; });
  });
  pop.querySelector("[data-msgr-close]").addEventListener("click", close);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { close(); dock.focus(); } });
})();
