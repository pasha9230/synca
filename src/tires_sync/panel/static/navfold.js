// Сворачивание разделов меню по заголовку (решение владельца 2026-11-02; 2026-12-27 — раскрыт только раздел открытой страницы).
// Подключён в <head>: .nav-js на <html> включает сворачивание (без скрипта видно всё меню), классы navo-* показывают
// раскрытые человеком разделы до отрисовки, без мигания. Выбор помнит браузер (localStorage): «k» — раздел раскрыт,
// «-k» — свёрнут (нужно только меню точки: его раздел раскрыт сам, data-open). Раздел текущей страницы открыт всегда,
// и сам по себе в память не попадает.
(function () {
  "use strict";
  var KEY = "ts-nav-open", SECS = ["sales", "orders", "goods", "stock", "money", "team"];
  var root = document.documentElement;
  root.classList.add("nav-js");
  var read = function () {
    try { return (localStorage.getItem(KEY) || "").split(" ").filter(function (k) { return SECS.indexOf(k.replace("-", "")) >= 0; }); } catch (e) { return []; }
  };
  var write = function (list) {
    try { localStorage.setItem(KEY, list.join(" ")); } catch (e) { /* private window: only this page */ }
  };
  read().forEach(function (k) { if (k.charAt(0) !== "-") root.classList.add("navo-" + k); });
  document.addEventListener("DOMContentLoaded", function () {
    var tour = !!document.querySelector("[data-tour-root]");   // «Обзор» points at menu links: all sections open while it runs
    var kept = read(), all = document.querySelector("[data-sb-all]"), secs = [];
    var label = function () {
      if (all) all.textContent = secs.every(function (s) { return s.isOpen(); }) ? "Свернуть все" : "Раскрыть все";
    };
    document.querySelectorAll(".sb-group[data-sec]").forEach(function (g) {
      var k = g.getAttribute("data-sec"), btn = g.querySelector(".sb-fold"), own = g.hasAttribute("data-open"), here = g.hasAttribute("data-current");
      if (!btn) return;
      var isOpen = function () { return !g.classList.contains("is-closed"); };
      var set = function (open) { g.classList.toggle("is-closed", !open); btn.setAttribute("aria-expanded", String(open)); };
      set(tour || here || kept.indexOf(k) >= 0 || (own && kept.indexOf("-" + k) < 0));
      secs.push({key: k, here: here, isOpen: isOpen, set: set});
      btn.addEventListener("click", function () {
        var open = !isOpen();
        set(open);
        write(read().filter(function (x) { return x.replace("-", "") !== k; }).concat(open ? k : "-" + k));
        label();
      });
    });
    if (all) all.addEventListener("click", function () {      // «Свернуть все» leaves the section of the open page
      var open = !secs.every(function (s) { return s.isOpen(); });
      secs.forEach(function (s) { s.set(open || s.here); });
      write(open ? secs.map(function (s) { return s.key; }) : []);
      label();
    });
    label();
    SECS.forEach(function (k) { root.classList.remove("navo-" + k); });
  });
})();
