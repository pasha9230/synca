(function () {
  "use strict";
  // «Работать как …»: the list closes on a click anywhere else and on Esc (the owner 2026-11-08)
  var box = document.querySelector("details.as-point");
  if (!box) return;
  // in the top bar (2026-12-23): the list drops under the button, its own scroll (topbar.css)
  // «Как B2B…»: the search narrows the clients already in the list as one types; «Найти» (Enter) asks the server for all of them
  var search = box.querySelector("[data-wa-search]"), list = box.querySelector("[data-wa-list]");
  if (search && list) search.addEventListener("input", function () {
    var q = search.value.trim().toLowerCase(), shown = 0;
    list.querySelectorAll("button").forEach(function (b) {
      var on = !q || (b.textContent + " " + b.value).toLowerCase().indexOf(q) >= 0;
      b.hidden = !on; if (on) shown += 1;
    });
    var none = list.querySelector("[data-wa-none]");
    none.textContent = "здесь не нашли"; none.hidden = shown > 0;
  });
  document.addEventListener("click", function (e) { if (box.open && !box.contains(e.target)) box.open = false; });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && box.open) { box.open = false; box.querySelector("summary").focus(); } });
})();
