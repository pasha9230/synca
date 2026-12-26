// «Сообщения» (routes_team, №82): новые сообщения открытого чата приходят сами (раз в 4 с, пока вкладка видна), страница не прыгает:
// стоит у последнего сообщения — остаётся у последнего; читает выше — остаётся где была, внизу кнопка «Новые сообщения». Отправка без
// перезагрузки (без JS форма уходит как обычно). Счётчики чатов слева и в меню обновляются из того же ответа.
(function () {
  "use strict";
  var box = document.querySelector("[data-team-chat]");
  var EVERY = 4000;

  function nearBottom() {
    var doc = document.documentElement;
    return (window.innerHeight + (window.scrollY || window.pageYOffset || 0)) >= doc.scrollHeight - 160;
  }
  function toBottom() { window.scrollTo(0, document.documentElement.scrollHeight); }

  function counters(data) {
    document.querySelectorAll("[data-chat]").forEach(function (a) {
      var n = (data.unread || {})[a.getAttribute("data-chat")] || 0, mark = a.querySelector("[data-unread]");
      if (!mark) return;
      mark.textContent = n; mark.hidden = !n;
    });
    document.querySelectorAll("[data-team-count]").forEach(function (m) { m.textContent = data.total || 0; m.hidden = !data.total; });
  }

  if (!box) return;
  var id = box.getAttribute("data-team-chat"), list = box.querySelector("[data-msgs]");
  var last = Number(box.getAttribute("data-last")) || 0, live = box.getAttribute("data-live") === "1", busy = false, mark = null;

  if (live && !window.location.hash) toBottom();

  function showMark() {
    if (mark) return;
    mark = document.createElement("button");
    mark.type = "button"; mark.className = "btn btn--primary btn--sm tm-new-mark"; mark.textContent = "Новые сообщения ↓";
    mark.addEventListener("click", function () { toBottom(); hideMark(); });
    box.insertBefore(mark, box.querySelector("[data-team-send]") || null);
  }
  function hideMark() { if (mark) { mark.remove(); mark = null; } }
  window.addEventListener("scroll", function () { if (mark && nearBottom()) hideMark(); }, {passive: true});

  function pull() {
    if (window.tiresSignedOut) clearInterval(timer);                        // the sign-in is over: no more looks until the page is loaded again
    if (!live || busy || document.hidden || window.tiresSignedOut) return Promise.resolve();
    busy = true;
    var stay = nearBottom();
    return fetch("/team/" + id + "/messages?after=" + last + "&seen=1", {credentials: "same-origin", headers: {"Accept": "application/json"}})
      .then(function (r) {
        if (r.redirected) { window.tiresSignedOut = true; clearInterval(timer); }
        if (!r.ok || r.redirected) throw new Error(r.status);
        return r.json();
      })
      .then(function (data) {
        if (data.last && data.last > last) {
          var empty = list.querySelector("[data-no-msgs]");
          if (empty) empty.remove();
          var tmp = document.createElement("div");
          tmp.innerHTML = data.html;
          Array.prototype.slice.call(tmp.children).forEach(function (node) {
            if (!document.getElementById(node.id)) list.appendChild(node);
          });
          last = data.last;
          if (stay) toBottom(); else showMark();
        }
        counters(data);
      })
      .catch(function () { /* no connection: the next look tries again */ })
      .then(function () { busy = false; });
  }
  var timer = setInterval(pull, EVERY);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) pull(); });

  var form = box.querySelector("[data-team-send]");
  if (!form || !window.fetch || !window.FormData) return;
  var field = form.querySelector("textarea"), file = form.querySelector("[data-team-file]"), fileName = form.querySelector("[data-file-name]");
  var error = form.querySelector("[data-send-error]"), sending = false;
  var KEY = "tires.team.draft:" + id;
  try { var kept = window.sessionStorage.getItem(KEY); if (kept && !field.value) field.value = kept; } catch (e) { /* private window */ }
  field.addEventListener("input", function () { try { window.sessionStorage.setItem(KEY, field.value); } catch (e) { /* nothing kept */ } });
  if (file) file.addEventListener("change", function () { fileName.textContent = file.files.length ? file.files[0].name : ""; });
  field.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : form.submit(); }
  });
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (sending) return;
    if (!field.value.trim() && !(file && file.files.length)) { field.focus(); return; }
    sending = true; error.hidden = true;
    var button = form.querySelector(".btn--primary");
    if (button) button.disabled = true;
    fetch(form.action, {method: "POST", body: new FormData(form), credentials: "same-origin", headers: {"X-Requested-With": "fetch", "Accept": "application/json"}})
      .then(function (r) {
        return r.json().catch(function () { return {ok: false, error: r.redirected ? "Не отправлено, вход завершён: обновите страницу и войдите снова." : "Не отправлено: обновите страницу."}; });
      })
      .then(function (data) {
        if (!data.ok) { error.textContent = data.error || "Не отправлено."; error.hidden = false; return; }
        field.value = ""; if (file) file.value = ""; if (fileName) fileName.textContent = "";
        try { window.sessionStorage.removeItem(KEY); } catch (e2) { /* nothing kept */ }
        if (!live) { window.location.href = "/team/" + id; return; }        // an older page was open: to the latest
        var after = function () { return busy ? new Promise(function (ok) { setTimeout(ok, 200); }).then(after) : pull(); };
        return after().then(toBottom);
      })
      .catch(function () { error.textContent = "Нет связи с панелью: сообщение не отправлено."; error.hidden = false; })
      .then(function () { sending = false; if (button) button.disabled = false; field.focus(); });
  });
})();
