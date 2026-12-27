/* The client's catalog (/shop, the owner's mock-up 2026-12-26): «−» / «+» of the quantity, the sum of what is chosen on «В корзину», the
   chips of the filters. The price is the client's own, already on the page (data-price of the form); how much there is only the server
   knows («Доступно N шт.»). Listens on the document: the rows shop_v2.js puts in place work too. */
(function () {
  "use strict";
  var NB = "\u00a0";
  function whole(value) { var n = parseInt(value, 10); return isFinite(n) ? n : 0; }
  function money(n) { return String(n).replace(/\B(?=(\d{3})+$)/g, NB) + NB + "₽"; }
  function show(form) {
    var input = form.querySelector("input[name=qty]"), out = form.querySelector("[data-buy-sum]");
    if (!input || !out) return;
    var qty = whole(input.value), price = whole(form.getAttribute("data-price")), max = whole(input.max);
    var fits = qty >= 1 && (!max || qty <= max);
    out.textContent = fits ? (out.getAttribute("data-more") || "") + qty + NB + "шт" + (price ? " · " + money(price * qty) : "")
                           : "от 1 до " + max + NB + "шт";
    form.querySelectorAll("[data-step]").forEach(function (b) {
      b.disabled = b.getAttribute("data-step") < 0 ? qty <= 1 : !!max && qty >= max;
    });
  }
  document.addEventListener("click", function (e) {
    var step = e.target.closest("[data-buy] [data-step]");
    if (step) {
      var form = step.closest("form"), input = form.querySelector("input[name=qty]"), max = whole(input.max) || Infinity;
      input.value = Math.min(max, Math.max(1, whole(input.value) + whole(step.getAttribute("data-step"))));
      show(form);
      return;
    }
    var chip = e.target.closest("[data-ff-focus]"), open = document.getElementById("shop-ff");
    if (!chip || !open) return;
    e.preventDefault();                                    // the chip opens the block at its field, never closes it
    open.checked = true;
    var field = document.querySelector({size: "#f2-w, #f2-fw, #f-w", season: "input[name=s]:checked",
                                        brand: "#f2-b, .shop-ff-body input[name=q]"}[chip.getAttribute("data-ff-focus")]);
    if (field) field.focus();
  });
  document.addEventListener("input", function (e) {
    var form = e.target.name === "qty" && e.target.closest("[data-buy]");
    if (form) show(form);
  });
  function all() { document.querySelectorAll("[data-buy]").forEach(show); }
  all();                                                   // a page of the browser's «back» keeps the typed quantity: the sum follows it
  window.addEventListener("pageshow", all);
})();
