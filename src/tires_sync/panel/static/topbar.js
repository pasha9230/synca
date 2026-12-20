(function () {
  "use strict";
  // «Работать как …»: the list closes on a click anywhere else and on Esc (the owner 2026-11-08)
  var box = document.querySelector("details.as-point");
  if (!box) return;
  box.querySelector("summary").addEventListener("click", function () {
    var app = document.querySelector(".app.is-collapsed");
    var toggle = app && app.querySelector(".sb-toggle");
    if (toggle && window.matchMedia("(min-width: 761px)").matches) toggle.click();
  });
  // the list stands at the very end of the menu: opened, it (and a group in it) is scrolled into sight
  var pop = box.querySelector(".as-point-pop");
  box.addEventListener("toggle", function () { if (box.open) pop.scrollIntoView({block: "nearest"}); }, true);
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
