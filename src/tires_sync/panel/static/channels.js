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

// «Бренды и условия» (2026-12-08): search, the filter (on / off / with a condition / without / differs), «Включить все» / «Выключить все» /
// «Как в общих» for the visible rows, the same for the ticked rows, a correction for the ticked rows. Saving: the one button, «было → станет».
(function () {
  function all(root, sel) { return [].slice.call(root.querySelectorAll(sel)); }
  var table = document.querySelector("[data-terms-table]");
  if (!table) return;
  var rows = all(table, "[data-terms-row]");
  var search = document.querySelector("[data-terms-search]"), filt = document.querySelector("[data-terms-filter]");
  function isOn(r) { return all(r, "[data-on]").some(function (c) { return c.checked; }); }
  function differs(r) {
    return all(r, "[data-on]").some(function (c) { return c.checked !== (c.getAttribute("data-default") === "1"); }) ||
      all(r, "input[data-col]").some(function (i) { return i.value.trim() !== ""; });
  }
  function filter() {
    var q = search ? search.value.trim().toLowerCase() : "", f = filt ? filt.value : "";
    rows.forEach(function (r) {
      var hide = q && r.getAttribute("data-terms-row").indexOf(q) === -1;
      if (!hide && f === "on") hide = !isOn(r);
      if (!hide && f === "off") hide = isOn(r);
      if (!hide && f === "cond") hide = r.getAttribute("data-cond") !== "1";
      if (!hide && f === "nocond") hide = r.getAttribute("data-cond") === "1";
      if (!hide && f === "diff") hide = !differs(r);
      r.hidden = hide;
    });
  }
  if (search) search.addEventListener("input", filter);
  if (filt) filt.addEventListener("change", filter);
  function act(r, what) {
    if (what === "on" || what === "off") all(r, "[data-on]").forEach(function (c) { c.checked = what === "on"; });
    if (what === "general") {
      all(r, "[data-on]").forEach(function (c) { c.checked = c.getAttribute("data-default") === "1"; });
      all(r, "input[data-col]").forEach(function (i) { i.value = ""; });
    }
  }
  all(document, "[data-terms-all]").forEach(function (b) {
    b.addEventListener("click", function () { rows.forEach(function (r) { if (!r.hidden) act(r, b.getAttribute("data-terms-all")); }); });
  });
  function picked() { return rows.filter(function (r) { return r.querySelector("[data-pick]").checked; }); }
  var count = document.querySelector("[data-terms-mass] [data-picked]");
  function recount() { if (count) count.textContent = picked().length; }
  all(table, "[data-pick]").forEach(function (c) { c.addEventListener("change", recount); });
  var pickAll = table.querySelector("[data-pick-all]");
  if (pickAll) pickAll.addEventListener("change", function () {
    rows.forEach(function (r) { if (!r.hidden) r.querySelector("[data-pick]").checked = pickAll.checked; });
    recount();
  });
  all(document, "[data-terms-mass] [data-mass]").forEach(function (b) {
    b.addEventListener("click", function () { picked().forEach(function (r) { act(r, b.getAttribute("data-mass")); }); });
  });
  var apply = document.querySelector("[data-terms-mass] [data-mass-apply]");
  if (apply) apply.addEventListener("click", function () {
    var v = document.querySelector("[data-terms-mass] [data-mass-value]").value.trim();
    var col = document.querySelector("[data-terms-mass] [data-mass-col]").value;
    if (!v) return;
    picked().forEach(function (r) {
      all(r, "input[data-col]").forEach(function (i) {
        var c = i.getAttribute("data-col");
        if (col === "" ? c !== "whole" : c === col) i.value = v;
      });
    });
  });

  // «Разделы поставщика → Диски»: «Включить все» / «Выключить все» of the brands and diameters (saving: «Проверить и сохранить»).
  all(document, "[data-wheel-choice]").forEach(function (box) {
    all(box, "[data-wheel-all]").forEach(function (b) {
      b.addEventListener("click", function () {
        all(box, "[data-wheel-on]").forEach(function (c) { c.checked = b.getAttribute("data-wheel-all") === "1"; });
      });
    });
  });

})();
