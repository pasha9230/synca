// «Настройки → Условия расчёта»: «Итого, %» = условия поставщика % + ЁЖ % while typing (the server counts it again on save)
(function () {
  var form = document.querySelector("[data-calc-terms]");
  if (!form) return;
  var a = form.querySelector("[data-calc-supplier]"), b = form.querySelector("[data-calc-our]"), out = form.querySelector("[data-calc-total]");
  function num(el) { var v = parseFloat(String(el.value || "").replace(/\s|%/g, "").replace(",", ".").replace("−", "-")); return isFinite(v) ? v : null; }
  function show() {
    var x = num(a), y = num(b);
    out.textContent = x === null || y === null ? "—" : (Math.round((x + y) * 100) / 100).toString().replace(".", ",") + " %";
  }
  a.addEventListener("input", show); b.addEventListener("input", show); show();
})();
