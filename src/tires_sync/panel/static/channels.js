// «Каналы продаж» (the owner 2026-12-07): conveniences only — without them every box and field is set by hand and saving still goes
// through «было → станет» on the server.
(function () {
  function all(root, sel) { return [].slice.call(root.querySelectorAll(sel)); }

  // «Что выгружать»: «Как общие» greys the values and ticks them all; «Вернуть к общим» picks «Как общие»; brand search, «Все» / «Никакие».
  all(document, "[data-block]").forEach(function (block) {
    var box = block.querySelector("[data-block-values]");
    function sync() {
      var general = block.querySelector("[data-block-mode][value=general]");
      var follow = general && general.checked;
      if (follow) all(box, "input[type=checkbox]").forEach(function (c) { c.checked = true; });
      box.style.opacity = follow ? "0.55" : "";
    }
    all(block, "[data-block-mode]").forEach(function (r) { r.addEventListener("change", sync); });
    all(box, "input[type=checkbox]").forEach(function (c) {
      c.addEventListener("change", function () { var own = block.querySelector("[data-block-mode][value=own]"); if (own) own.checked = true; sync(); });
    });
    var back = block.querySelector("[data-back]");
    if (back) back.addEventListener("click", function () { block.querySelector("[data-block-mode][value=general]").checked = true; sync(); });
    var search = block.querySelector("[data-brand-search]");
    if (search) search.addEventListener("input", function () {
      var q = search.value.trim().toLowerCase();
      all(box, "[data-value]").forEach(function (l) { l.hidden = q && l.getAttribute("data-value").indexOf(q) === -1; });
    });
    all(block, "[data-all]").forEach(function (b) {
      b.addEventListener("click", function () {
        block.querySelector("[data-block-mode][value=own]").checked = true;
        all(box, "[data-value]").forEach(function (l) { if (!l.hidden) l.querySelector("input").checked = b.getAttribute("data-all") === "1"; });
        sync();
      });
    });
    sync();
  });

  // The list of channels: search by name (2026-12-08).
  var chSearch = document.querySelector("[data-channel-search]");
  if (chSearch) chSearch.addEventListener("input", function () {
    var q = chSearch.value.trim().toLowerCase();
    all(document, "[data-channel-cards] [data-name], tr[data-name]").forEach(function (el) {
      el.hidden = q && el.getAttribute("data-name").indexOf(q) === -1;
    });
  });

  // «Свои бренды»: search, «Включить все» / «Выключить все» (the visible rows; saved by the one button, through «было → станет»).
  var ownTable = document.querySelector("[data-own-table]");
  if (ownTable) {
    var ownSearch = document.querySelector("[data-own-search]");
    if (ownSearch) ownSearch.addEventListener("input", function () {
      var q = ownSearch.value.trim().toLowerCase();
      all(ownTable, "[data-own-row]").forEach(function (r) { r.hidden = q && r.getAttribute("data-own-row").indexOf(q) === -1; });
    });
    all(document, "[data-own-all]").forEach(function (b) {
      b.addEventListener("click", function () {
        all(ownTable, "[data-own-row]").forEach(function (r) { if (!r.hidden) r.querySelector("[data-own-on]").checked = b.getAttribute("data-own-all") === "1"; });
      });
    });
  }

  // «Цены и наценки»: search, «только отличия», pick rows, «Применить к выбранным» / «Вернуть к общим».
  var table = document.querySelector("[data-price-table]");
  if (!table) return;
  var rows = all(table, "[data-price-row]"), search = document.querySelector("[data-price-search]"), only = document.querySelector("[data-only-diff]");
  function filter() {
    var q = search ? search.value.trim().toLowerCase() : "";
    rows.forEach(function (r) {
      r.hidden = (q && r.getAttribute("data-price-row").indexOf(q) === -1) || (only && only.checked && !r.hasAttribute("data-differs"));
    });
  }
  if (search) search.addEventListener("input", filter);
  if (only) only.addEventListener("change", filter);
  var picked = document.querySelector("[data-picked]");
  function count() { if (picked) picked.textContent = all(table, "[data-pick]:checked").length; }
  all(table, "[data-pick]").forEach(function (c) { c.addEventListener("change", count); });
  var pickAll = table.querySelector("[data-pick-all]");
  if (pickAll) pickAll.addEventListener("change", function () {
    rows.forEach(function (r) { if (!r.hidden) r.querySelector("[data-pick]").checked = pickAll.checked; });
    count();
  });
  function each(fn) {
    var col = document.querySelector("[data-mass-col]").value;
    rows.forEach(function (r) {
      if (!r.querySelector("[data-pick]").checked) return;
      all(r, "input[data-col]").forEach(function (i) {
        var c = i.getAttribute("data-col");
        if (col === "" ? c !== "whole" : c === col) fn(i);
      });
    });
  }
  var apply = document.querySelector("[data-mass-apply]"), clear = document.querySelector("[data-mass-clear]");
  if (apply) apply.addEventListener("click", function () {
    var v = document.querySelector("[data-mass-value]").value.trim();
    if (v) each(function (i) { i.value = v; });
  });
  if (clear) clear.addEventListener("click", function () { each(function (i) { i.value = ""; }); });
})();
