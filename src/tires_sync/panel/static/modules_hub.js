// «Настройки → Модули» (modules_hub, 2026-12-12): the search over the rows; without the script every row is shown
(function () {
  var box = document.querySelector("[data-mh-search]");
  if (!box) return;
  var none = document.querySelector("[data-mh-none]");
  function apply() {
    var words = box.value.toLowerCase().split(/\s+/).filter(Boolean), shown = 0;
    document.querySelectorAll("[data-mh-group]").forEach(function (group) {
      var left = 0;
      group.querySelectorAll("[data-mh-row]").forEach(function (row) {
        var text = row.getAttribute("data-mh-text") || "";
        var ok = words.every(function (w) { return text.indexOf(w) !== -1; });
        row.hidden = !ok;
        if (ok) left++;
      });
      group.hidden = left === 0;
      shown += left;
    });
    if (none) none.hidden = shown !== 0;
  }
  box.addEventListener("input", apply);
})();
