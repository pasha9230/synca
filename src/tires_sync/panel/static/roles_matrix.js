// «Настройки → Роли и права» (2026-12-26): the search of a right, the unsaved changes of a role, «было → станет» of a person's role.
// Without the script everything is shown and every button works.
(function () {
  "use strict";
  // the search: rows that do not match are hidden, the groups with a match open; cleared — the groups as they were
  var box = document.querySelector("[data-roles-search]"), empty = document.querySelector("[data-roles-empty]"), was = null;
  var groups = Array.prototype.slice.call(document.querySelectorAll("[data-roles-group]"));
  if (box) {
    box.addEventListener("input", function () {
      var q = box.value.trim().toLowerCase().replace(/ё/g, "е"), found = false;
      if (q && !was) was = groups.map(function (g) { return g.open; });
      groups.forEach(function (g) {                      // opened by the search: not what app.js (13f) remembers for the next page
        var key = g.getAttribute("data-remember") || g.getAttribute("data-remember-off");
        if (key && q) { g.removeAttribute("data-remember"); g.setAttribute("data-remember-off", key); }
        else if (key) setTimeout(function () { if (!was) g.setAttribute("data-remember", key); }, 100);
      });
      groups.forEach(function (group, n) {
        var any = false;
        group.querySelectorAll("[data-roles-row]").forEach(function (row) {
          var show = !q || (row.getAttribute("data-text") || "").replace(/ё/g, "е").indexOf(q) !== -1;
          row.hidden = !show;
          if (show) any = true;
        });
        group.hidden = !any;
        if (any) found = true;
        if (group.tagName === "DETAILS") group.open = q ? any : (was ? was[n] : group.open);
      });
      if (!q) was = null;
      if (empty) empty.hidden = found;
    });
    box.addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });      // Enter looks, never saves the role
  }

  // the rights of the role: what is changed and not saved yet
  var form = document.querySelector("[data-role-form]"), sending = false;
  if (form) {
    var bar = form.querySelector("[data-role-bar]"), text = form.querySelector("[data-role-count]"), cancel = form.querySelector("[data-role-cancel]");
    var idle = text.textContent;
    var count = function () {
      var n = 0;
      form.querySelectorAll("[data-roles-row]").forEach(function (row) {
        var changed = Array.prototype.some.call(row.querySelectorAll("input"), function (i) { return i.checked !== i.defaultChecked; });
        row.classList.toggle("is-changed", changed);
        if (changed) n++;
      });
      groups.forEach(function (g) {
        var rows = g.querySelectorAll("[data-roles-row]"), on = 0, badge = g.querySelector("[data-group-count]");
        rows.forEach(function (row) { if (row.querySelector("input[type=checkbox]:checked, input[type=radio]:checked:not([value='0'])")) on++; });
        badge.textContent = on + " из " + rows.length;
        badge.className = "badge " + (on ? "badge--brand" : "badge--neutral");
      });
      bar.classList.toggle("is-dirty", n > 0);
      text.textContent = n ? "Не сохранено изменений: " + n : idle;
      cancel.hidden = !n;
      return n;
    };
    form.addEventListener("change", count);
    form.addEventListener("submit", function () { sending = true; });
    cancel.addEventListener("click", function () { form.reset(); if (box) box.dispatchEvent(new Event("input")); count(); });
    window.addEventListener("pageshow", function () { sending = false; count(); });
    window.addEventListener("beforeunload", function (e) { if (!sending && count()) { e.preventDefault(); e.returnValue = ""; } });
  }

  // a person: «Сменить» appears with another role (or point), the window says what will change
  document.querySelectorAll("[data-person-role]").forEach(function (f) {
    var role = f.elements.role, point = f.querySelector("[data-person-point]"), save = f.querySelector("[data-person-save]");
    var first = role.value, firstPoint = point.value, firstBase = role.options[role.selectedIndex].getAttribute("data-base");
    function show() {
      var opt = role.options[role.selectedIndex], base = opt.getAttribute("data-base"), other = role.value !== first;
      point.hidden = base !== "point" || !other;
      point.required = !point.hidden;
      if (!other) point.value = firstPoint;
      save.hidden = !other;
      var staff = function (b) { return b !== "client" && b !== "driver" && b !== "point"; };
      f.setAttribute("data-confirm-title", "Сменить роль?");
      f.setAttribute("data-confirm", f.getAttribute("data-name") + ": было «" + f.getAttribute("data-was") + "», станет «" + opt.textContent + "». Права поменяются сразу."
        + (f.hasAttribute("data-own") ? " Личные права этого человека сбросятся." : "")
        + (base === "owner" ? " Администратор может всё: люди, роли, деньги, настройки." : (firstBase && !staff(firstBase) && staff(base) ? " Человек увидит служебные разделы панели." : "")));
      f.setAttribute("data-confirm-ok", "Сменить");
    }
    role.addEventListener("change", show);
    window.addEventListener("pageshow", show);
    show();
  });
})();
