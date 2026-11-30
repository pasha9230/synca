// «Финансы → Расчёт по файлу» (finance_file.html): the period, the search and «только …» hide rows; «Выбрать / Снять все видимые» tick
// the rows shown. The server counts the ticked rows within the period again (finance_file.pick): this is only the view.
(function () {
  var form = document.querySelector("[data-file-calc]");
  if (!form) return;
  var rows = Array.prototype.slice.call(form.querySelectorAll("[data-row]"));
  var from = form.querySelector("[data-file-from]"), to = form.querySelector("[data-file-to]");
  var search = form.querySelector("[data-file-search]"), only = form.querySelector("[data-file-only]");
  var count = form.querySelector("[data-file-count]");
  function box(tr) { return tr.querySelector("input[name=pick]"); }
  function inPeriod(tr) {
    var day = tr.getAttribute("data-day") || "", a = from.value, b = to.value;
    if (!a && !b) return true;
    if (!day) return false;
    return (!a || day >= a) && (!b || day <= b);
  }
  function show() {
    var text = (search.value || "").trim().toLowerCase(), mode = only.value, shown = 0, picked = 0;
    rows.forEach(function (tr) {
      var ok = inPeriod(tr) && (!text || tr.textContent.toLowerCase().indexOf(text) >= 0);
      if (ok && mode === "problems") ok = tr.hasAttribute("data-problem");
      if (ok && mode === "picked") ok = box(tr).checked;
      tr.hidden = !ok;
      if (ok) shown += 1;
      if (inPeriod(tr) && box(tr).checked) picked += 1;
    });
    count.textContent = "Показано: " + shown + " · в расчёт (отмечено в периоде): " + picked;
  }
  function tick(value) {
    rows.forEach(function (tr) { if (!tr.hidden) box(tr).checked = value; });
    show();
  }
  form.querySelector("[data-file-all]").addEventListener("click", function () { tick(true); });
  form.querySelector("[data-file-none]").addEventListener("click", function () { tick(false); });
  [from, to, only].forEach(function (el) { el.addEventListener("change", show); });
  search.addEventListener("input", show);
  form.addEventListener("change", function (e) { if (e.target.name === "pick") show(); });
  show();
})();
