(function () {
  "use strict";
  var btn = document.getElementById("bell-btn"), pop = document.getElementById("bell-pop"),
      list = document.getElementById("bell-list"), badge = document.getElementById("bell-badge");
  if (!btn || !pop || !list) return;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  var over = false, OVER = "Вход завершён: обновите страницу и войдите снова";
  function load() {
    if (window.tiresSignedOut) { over = true; clearInterval(timer); return Promise.reject(new Error("signed out")); }    // until the page is loaded again
    return fetch("/alerts/feed", {credentials: "same-origin", headers: {"Accept": "application/json"}}).then(function (r) {
      if (r.redirected) { over = window.tiresSignedOut = true; clearInterval(timer); }                                                     // an expired login answers with the login page
      if (!r.ok || r.redirected) throw new Error(r.status);
      return r.json();
    });
  }
  function offline(on) {
    btn.classList.toggle("is-offline", on);
    btn.title = on ? (over ? OVER : "Нет связи с панелью: уведомления не обновляются") : "";
  }
  function fill(data) {
    list.textContent = "";
    if (!data.items.length) { list.appendChild(el("div", "bell-empty", "Нет новых")); return; }
    data.items.forEach(function (it) {
      var a = el("a", "bell-row");
      a.href = it.href || "/orders/" + encodeURIComponent(it.order_id);
      if (it.news) a.setAttribute("data-news-open", it.news);                  // the news of the office: opened over the page (panel_news.js)
      a.appendChild(el("span", "bell-dot bell-dot--" + (["red", "yellow"].indexOf(it.level) >= 0 ? it.level : "green")));
      var body = el("div", "bell-body");
      body.appendChild(el("div", "bell-title", it.title || ("Заказ №" + it.order_id)));
      if (it.details) body.appendChild(el("div", "bell-details", it.details));
      if (it.text) body.appendChild(el("div", "bell-text", it.text + (it.more ? " · ещё " + it.more : "")));
      if (it.action) body.appendChild(el("div", "bell-do", it.action));
      a.appendChild(body);
      a.appendChild(el("span", "bell-time", it.at));
      list.appendChild(a);
    });
  }
  function count(data) {                                                       // the number on the bell (the owner 2026-12-04): 0 — no badge
    if (!badge) return;
    var n = parseInt(data.count, 10) || 0;
    badge.hidden = n <= 0;
    badge.textContent = n > 99 ? "99+" : String(n);
    badge.classList.toggle("bell-badge--red", !!data.red);
    btn.setAttribute("aria-label", n > 0 ? "Уведомления: " + n : "Уведомления");
  }
  function refresh(withList) {
    return load().then(function (data) {
      offline(false);
      count(data);
      if (withList) fill(data);
    }).catch(function () {
      offline(true);
      if (withList) { list.textContent = ""; list.appendChild(el("div", "bell-empty", over ? OVER : "Нет связи с панелью: обновите страницу")); }
    });
  }
  function open() {
    pop.hidden = false; btn.setAttribute("aria-expanded", "true");
    list.textContent = ""; list.appendChild(el("div", "bell-empty", "Загружаю…"));
    refresh(true);
  }
  function close() { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); }

  btn.addEventListener("click", function () { if (pop.hidden) open(); else close(); });
  document.getElementById("bell-close").addEventListener("click", close);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { close(); btn.focus(); } });
  document.addEventListener("click", function (e) { if (!pop.hidden && !document.getElementById("bell").contains(e.target)) close(); });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(!pop.hidden); });
  var timer = setInterval(function () { if (!document.hidden) refresh(!pop.hidden); }, 60000);
})();
