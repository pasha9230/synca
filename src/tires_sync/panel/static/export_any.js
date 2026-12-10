/* «Выгрузить» (export_any, the owner 2026-12-10): ↑ ↓ instead of the numbers «№», «Все / Ничего / Как в прошлый раз». The form works
   without this file too (the numbers set the order). A static file: the CSP of the client's panel forbids inline scripts. */
(function () {
  "use strict";
  function renumber(list) {
    var items = list.querySelectorAll("[data-key]");
    for (var i = 0; i < items.length; i++) {
      var pos = items[i].querySelector("input[type=number]");
      if (pos) pos.value = String(i + 1);
    }
  }
  function tick(form, keys) {
    var boxes = form.querySelectorAll("input[name=xc]");
    for (var i = 0; i < boxes.length; i++) boxes[i].checked = keys === null || keys.indexOf(boxes[i].value) >= 0;
    sync(form);
  }
  function sync(form) {
    var go = form.querySelector("[data-xport-go]");
    if (go) go.disabled = !form.querySelector("input[name=xc]:checked");
  }
  function setup(form) {
    var list = form.querySelector("[data-xport-list]");
    if (!list) return;
    var tools = form.querySelector("[data-xport-tools]");
    if (tools) tools.hidden = false;
    var pos = form.querySelectorAll("[data-xport-pos]"), moves = form.querySelectorAll("[data-xport-move]"), i;
    for (i = 0; i < pos.length; i++) pos[i].hidden = true;
    for (i = 0; i < moves.length; i++) moves[i].hidden = false;
    form.addEventListener("click", function (e) {
      var t = e.target.closest ? e.target.closest("button") : null;
      if (!t || !form.contains(t)) return;
      var item = t.closest("[data-key]");
      if (t.hasAttribute("data-xport-up") && item && item.previousElementSibling) {
        list.insertBefore(item, item.previousElementSibling); renumber(list); t.focus();
      } else if (t.hasAttribute("data-xport-down") && item && item.nextElementSibling) {
        list.insertBefore(item.nextElementSibling, item); renumber(list); t.focus();
      } else if (t.hasAttribute("data-xport-all")) {
        tick(form, null);
      } else if (t.hasAttribute("data-xport-none")) {
        tick(form, []);
      } else if (t.hasAttribute("data-xport-last")) {
        var last = (form.getAttribute("data-last") || "").split(",").filter(Boolean);
        for (i = last.length - 1; i >= 0; i--) {           // the last order on top, then the rest as they are
          var li = list.querySelector('[data-key="' + last[i].replace(/["\\]/g, "") + '"]');
          if (li) list.insertBefore(li, list.firstElementChild);
        }
        renumber(list);
        tick(form, last);
      }
    });
    form.addEventListener("change", function () { sync(form); });
    if (form.hasAttribute("data-live")) form.addEventListener("submit", function () {
      var drop = form.getAttribute("data-live").split(","), old = form.querySelectorAll("[data-xport-carry]"), k;
      for (k = 0; k < old.length; k++) old[k].parentNode.removeChild(old[k]);
      new URLSearchParams(window.location.search).forEach(function (value, name) {   // the filters as the page shows them now
        if (name === "xc" || name === "xf" || name === "x" || name === "xk" || name.indexOf("xo_") === 0 || drop.indexOf(name) >= 0) return;
        var input = document.createElement("input");
        input.type = "hidden"; input.name = name; input.value = value; input.setAttribute("data-xport-carry", "");
        form.insertBefore(input, form.firstChild);
      });
    });
    sync(form);
  }
  function init() {
    var forms = document.querySelectorAll("[data-xport-form]");
    for (var i = 0; i < forms.length; i++) setup(forms[i]);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
