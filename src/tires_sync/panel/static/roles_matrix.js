// «Настройки → Роли и права», the table «роль × функция»: «Найти строку» hides the rows that do not match (and a group left empty).
// Without the script the whole table is shown.
(function () {
  "use strict";
  var box = document.querySelector("[data-roles-search]");
  var table = document.querySelector("[data-roles-matrix]");
  if (!box || !table) return;
  box.addEventListener("input", function () {
    var q = box.value.trim().toLowerCase();
    table.querySelectorAll("[data-roles-group]").forEach(function (group) {
      var any = false;
      group.querySelectorAll("[data-roles-row]").forEach(function (row) {
        var show = !q || (row.getAttribute("data-text") || "").indexOf(q) !== -1;
        row.hidden = !show;
        if (show) any = true;
      });
      group.hidden = !any;
    });
  });
})();
