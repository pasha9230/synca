(function () {
  "use strict";
  // «Работать как точка»: the list closes on a click anywhere else and on Esc (the owner 2026-11-08)
  var box = document.querySelector("details.as-point");
  if (!box) return;
  box.querySelector("summary").addEventListener("click", function () {
    var app = document.querySelector(".app.is-collapsed");
    var toggle = app && app.querySelector(".sb-toggle");
    if (toggle && window.matchMedia("(min-width: 761px)").matches) toggle.click();
  });
  document.addEventListener("click", function (e) { if (box.open && !box.contains(e.target)) box.open = false; });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && box.open) { box.open = false; box.querySelector("summary").focus(); } });
})();
