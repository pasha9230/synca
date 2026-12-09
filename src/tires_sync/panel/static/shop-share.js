/* «Поделиться» of the client's panel (2026-12-08): «Копировать» of a link, the sums of the form
   recounted while typing. Everything works without it (the forms post to the server; «Пересчитать» recounts there). */
(function () {
  "use strict";
  Array.prototype.forEach.call(document.querySelectorAll("[data-copy]"), function (btn) {
    var input = btn.closest("[data-share]").querySelector("[data-share-url]");
    if (!input || !navigator.clipboard) { return; }
    btn.hidden = false;
    btn.addEventListener("click", function () {
      navigator.clipboard.writeText(input.value).then(function () { btn.textContent = "Скопировано"; });
    });
  });
  var form = document.querySelector("[data-share-form]");
  if (form) {
    var rub = function (n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " ₽"; };
    var recount = function () {
      var total = 0, gain = 0;
      Array.prototype.forEach.call(form.querySelectorAll("[data-share-line]"), function (line) {
        var qty = parseInt(line.querySelector("[data-qty]").value, 10) || 0;
        var input = line.querySelector("[data-price]");
        var price = parseInt(String(input.value).replace(/\D/g, ""), 10) || 0;
        var buy = parseInt(input.getAttribute("data-buy"), 10) || 0;
        line.querySelector("[data-diff]").textContent = rub(price - buy);
        line.querySelector("[data-sum]").textContent = rub(price * qty);
        line.querySelector("[data-gain]").textContent = rub((price - buy) * qty);
        total += price * qty; gain += (price - buy) * qty;
      });
      form.querySelector("[data-total]").textContent = rub(total);
      form.querySelector("[data-total-gain]").textContent = rub(gain);
    };
    form.addEventListener("input", recount);
  }
})();
