// «Чаты → Точки / Клиенты B2B» и окно «Офис» у точки и B2B-клиента (routes_messenger, макет 4): новые сообщения приходят сами (раз в
// N секунд, пока вкладка видна), отправка без перезагрузки, быстрые ответы. Без JS всё работает обычными ссылками и формами.
(function () {
  "use strict";
  var FAR = 2147483647;

  function nearBottom(list) { return list.scrollHeight - list.scrollTop - list.clientHeight < 120; }
  function toBottom(list) { list.scrollTop = list.scrollHeight; }

  function getJSON(url) {
    return fetch(url, {credentials: "same-origin", headers: {"Accept": "application/json"}})
      .then(function (r) { if (!r.ok || r.redirected) throw new Error(r.status); return r.json(); });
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
    toBottom(list);
    function pull() {
      if (busy || document.hidden) return Promise.resolve();
      busy = true;
      var stay = nearBottom(list);
      return getJSON(base + "/messages?after=" + last + "&seen=1").then(function (data) {
        if (data.last && data.last > last) {
          var empty = list.querySelector("[data-no-msgs]");
          if (empty) empty.remove();
          var tmp = document.createElement("div");
          tmp.innerHTML = data.html;
          Array.prototype.slice.call(tmp.children).forEach(function (node) { if (!document.getElementById(node.id)) list.appendChild(node); });
          last = data.last;
          if (stay) toBottom(list);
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
    var onVisible = function () { if (!document.hidden) pull(); };
    document.addEventListener("visibilitychange", onVisible);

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
          .then(function (r) { return r.json().catch(function () { return {ok: false, error: "Не отправлено: обновите страницу."}; }); })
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
    return function () { clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }

  // the page of a dialog (the office's, the point's, the client's)
  var page = document.querySelector(".page [data-msgr]");
  if (page && window.fetch) start(page);

  // the icon at the bottom left: the digit of the unread, the window
  var dock = document.querySelector("[data-msgr-dock]"), pop = document.querySelector("[data-msgr-pop]");
  if (!dock || !pop || !window.fetch || !window.DOMParser) return;
  var base = dock.getAttribute("data-msgr-dock"), mark = dock.querySelector("[data-msgr-n]"), holder = pop.querySelector("[data-msgr-body]");
  var stop = null, every = (Number(dock.getAttribute("data-every")) || 5) * 1000;
  function digit(n) { mark.textContent = n; mark.hidden = !n; }
  function look() {
    if (document.hidden || !pop.hidden) return;
    getJSON(base + "/messages?after=" + FAR).then(function (data) { digit(data.unread || 0); }).catch(function () { /* the next look */ });
  }
  setInterval(look, every * 3);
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
