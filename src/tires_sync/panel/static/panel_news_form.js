/* «Кому» of a news (panel_news_form.html): the search, the count, a whole group or company takes its people (their ticks rest, shown ticked).
   The server counts again: without this script the form works the same. */
(function () {
  "use strict";
  var box = document.querySelector("[data-pick]"), all = box && box.querySelector("[data-pick-all]");
  if (!all) return;
  var ones = Array.prototype.slice.call(box.querySelectorAll("[data-pick-one]")), wholes = Array.prototype.slice.call(box.querySelectorAll("[data-pick-whole]"));
  var q = box.querySelector("[data-pick-q]"), none = box.querySelector("[data-pick-none]"), n = document.querySelector("[data-pick-n]");
  var own = new Map();                                           // what the person ticked, under a whole one
  ones.concat(wholes).forEach(function (c) { own.set(c, c.checked); });

  function over(c) {                                             // is a whole one above this tick on
    if (all.checked) return true;
    var company = c.closest("[data-pick-company]"), group = c.closest("[data-pick-group]");
    var cw = company && company.querySelector("[data-pick-whole]"), gw = group.querySelector("legend [data-pick-whole]");
    return (cw && cw !== c && own.get(cw)) || (gw !== c && own.get(gw));
  }
  function draw() {
    wholes.concat(ones).forEach(function (c) { var up = !!over(c); c.disabled = up; c.checked = up || own.get(c); });
    n.textContent = ones.filter(function (c) { return c.checked; }).length;
  }
  function find() {
    var words = q.value.toLowerCase().split(/\s+/).filter(Boolean), any = false;
    function hit(text) { return words.every(function (w) { return text.indexOf(w) >= 0; }); }
    box.querySelectorAll("[data-pick-row]").forEach(function (r) { r.hidden = !hit(r.getAttribute("data-pick-row")); });
    box.querySelectorAll("[data-pick-company]").forEach(function (c) { c.hidden = !c.querySelector("[data-pick-row]:not([hidden])"); });
    box.querySelectorAll("[data-pick-group]").forEach(function (g) {
      g.hidden = !g.querySelector("[data-pick-row]:not([hidden])");
      any = any || !g.hidden;
      g.querySelector("[data-pick-found]").textContent = words.length ? "Отметить найденных" : "Отметить каждого по отдельности";
    });
    none.hidden = any;
  }
  box.addEventListener("change", function (e) { if (own.has(e.target)) own.set(e.target, e.target.checked); draw(); });
  box.querySelectorAll("[data-pick-found]").forEach(function (b) {
    b.hidden = false;
    b.addEventListener("click", function () {
      b.closest("[data-pick-group]").querySelectorAll("[data-pick-row]:not([hidden]) [data-pick-one]").forEach(function (c) { own.set(c, true); });
      draw();
    });
  });
  q.addEventListener("input", find);
  q.addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });
  box.querySelector("[data-pick-find]").hidden = false;
  document.querySelector("[data-pick-count]").hidden = false;
  window.addEventListener("pageshow", function (e) { if (e.persisted) draw(); });
  draw();
})();
