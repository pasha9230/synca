// Сворачивание разделов меню по заголовку (решение владельца 2026-11-02; 2026-12-27 — раскрыт только раздел открытой страницы).
// Подключён в <head>: .nav-js на <html> включает сворачивание (без скрипта видно всё меню), классы navo-* показывают
// раскрытые человеком разделы до отрисовки, без мигания. Выбор помнит браузер (localStorage): ts-nav-open — раскрытые разделы офиса.
// Меню точки (data-open) — как раньше: раскрыто само, свёрнутое человеком — в ts-nav-closed (классы navc-*).
// Раздел текущей страницы открыт всегда, и сам по себе в память не попадает.
(function () {
  "use strict";
  var OPENED = "ts-nav-open", CLOSED = "ts-nav-closed", SECS = ["sales", "orders", "goods", "stock", "money", "team"];
  var root = document.documentElement;
  root.classList.add("nav-js");
  var read = function (key) {
    try { return (localStorage.getItem(key) || "").split(" ").filter(function (k) { return SECS.indexOf(k) >= 0; }); } catch (e) { return []; }
  };
  var write = function (key, list) {
    try { localStorage.setItem(key, list.join(" ")); } catch (e) { /* private window: only this page */ }
  };
  read(OPENED).forEach(function (k) { root.classList.add("navo-" + k); });
  read(CLOSED).forEach(function (k) { root.classList.add("navc-" + k); });
  document.addEventListener("DOMContentLoaded", function () {
    var tour = !!document.querySelector("[data-tour-root]");   // «Обзор» points at menu links: all sections open while it runs
    var opened = read(OPENED), closed = read(CLOSED), all = document.querySelector("[data-sb-all]"), secs = [];
    var label = function () {
      if (all) all.textContent = secs.every(function (s) { return s.isOpen(); }) ? "Свернуть все" : "Раскрыть все";
    };
    document.querySelectorAll(".sb-group[data-sec]").forEach(function (g) {
      var k = g.getAttribute("data-sec"), btn = g.querySelector(".sb-fold"), own = g.hasAttribute("data-open"), here = g.hasAttribute("data-current");
      if (!btn) return;
      var isOpen = function () { return !g.classList.contains("is-closed"); };
      var set = function (open) { g.classList.toggle("is-closed", !open); btn.setAttribute("aria-expanded", String(open)); };
      set(tour || here || (own ? closed.indexOf(k) < 0 : opened.indexOf(k) >= 0));
      secs.push({key: k, here: here, isOpen: isOpen, set: set});
      btn.addEventListener("click", function () {
        var open = !isOpen(), key = own ? CLOSED : OPENED;
        set(open);
        write(key, read(key).filter(function (x) { return x !== k; }).concat(open !== own ? k : []));   // the list keeps what differs from the start
        label();
      });
    });
    if (all) all.addEventListener("click", function () {      // «Свернуть все» leaves the section of the open page
      var open = !secs.every(function (s) { return s.isOpen(); });
      secs.forEach(function (s) { s.set(open || s.here); });
      write(OPENED, open ? secs.map(function (s) { return s.key; }) : []);
      label();
    });
    label();
    SECS.forEach(function (k) { root.classList.remove("navo-" + k, "navc-" + k); });
  });
})();
