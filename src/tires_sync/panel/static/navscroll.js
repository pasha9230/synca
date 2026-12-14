// Меню слева не прыгает при переходе между разделами (владелец 2026-12-14).
// Подключён синхронно сразу после </aside> (base.html): меню уже разобрано, страница ещё нет —
// прокрутка меню и «только иконки» ставятся до первой отрисовки, без анимации и мигания.
// Прокрутка меню хранится на вкладку (sessionStorage) отдельно для компьютера и телефона (меню-шторка);
// нет сохранённой — меню прокручивается к открытому разделу, только если его не видно.
(function () {
  "use strict";
  var KEY = "ts-nav-scroll";
  var box = document.getElementById("sidebar"), app = box && box.parentNode;
  if (!box) return;
  var wide = function () { return !window.matchMedia || window.matchMedia("(min-width: 1024px)").matches; };
  // «Свернуть меню» (app.js, ts-sb-collapsed): ставим сразу, иначе меню сначала широкое, потом схлопывается
  try { if (app && app.classList.contains("app") && localStorage.getItem("ts-sb-collapsed") === "1") app.classList.add("is-collapsed"); } catch (e) { /* private window */ }
  // the scroll is kept from the first section, not from the top: «Свернуть меню» (app.js) adds its button above the sections later,
  // the browser keeps the visible links in place (scroll anchoring) — a bare scrollTop would grow by that button at every page
  var base = function () { var g = box.querySelector(".sb-group"); return g ? g.offsetTop : 0; };
  var mode = wide() ? "w" : "n";
  var saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { saved = null; }
  var show = function () {                            // the open page's link out of sight (a folded section of the last page) → into view
    var on = box.querySelector(".sb-link.is-active");
    if (!on) return;
    var b = box.getBoundingClientRect(), r = on.getBoundingClientRect();
    if (r.top < b.top || r.bottom > b.bottom) box.scrollTop += r.top - b.top - Math.max(0, (b.height - r.height) / 2);
  };
  if (saved && saved.m === mode && typeof saved.t === "number") { box.scrollTop = saved.t + base(); }
  show();
  var want = box.scrollTop - base();
  // Safari keeps no anchor: the button of «Свернуть меню» (app.js, later) would push the links down — put them back once, if not scrolled since
  var moved = false;
  box.addEventListener("wheel", function () { moved = true; }, {passive: true});
  box.addEventListener("touchstart", function () { moved = true; }, {passive: true});
  document.addEventListener("DOMContentLoaded", function () { if (!moved) box.scrollTop = want + base(); });
  var keep = function () {
    try { sessionStorage.setItem(KEY, JSON.stringify({m: wide() ? "w" : "n", t: box.scrollTop - base()})); } catch (e) { /* private window */ }
  };
  box.addEventListener("click", keep, true);          // a menu link: saved before the page goes
  window.addEventListener("pagehide", keep);           // any other way away (a link on the page, a form, back)
})();
