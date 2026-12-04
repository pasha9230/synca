// «Вес и объём» of the catalog card (routes_tire_spec): only a view, nothing saved nor added to an order; the line «N шт.» recounted while the quantity is typed, as the server prints it
// (tire_spec.line: up to 2 digits of kg, 3 of m³, a comma; an unknown value in words, never 0). Without the script: «Посчитать» (?qty=N).
(function () {
  function num(value, digits) {
    var text = value.toFixed(digits).replace(/\.?0+$/, "");
    var parts = text.split(".");
    return parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, " ") + (parts[1] ? "," + parts[1] : "");
  }
  document.querySelectorAll("[data-tire-spec]").forEach(function (box) {
    var field = box.querySelector("[data-spec-qty]");
    var out = box.querySelector("[data-spec-many]");
    if (!field || !out) return;
    var w = box.getAttribute("data-weight"), v = box.getAttribute("data-volume");
    var weight = w === "" ? null : parseFloat(w), volume = v === "" ? null : parseFloat(v);
    field.addEventListener("input", function () {
      var raw = (field.value || "").trim();
      if (!/^\d+$/.test(raw) || parseInt(raw, 10) < 1) { out.textContent = "введите количество"; return; }
      var qty = Math.min(parseInt(raw, 10), 9999);
      if (weight === null && volume === null) { out.textContent = "вес не указан"; return; }
      out.textContent = (weight === null ? "вес не указан" : num(weight * qty, 2) + " кг") + " · "
        + (volume === null ? "объём не указан" : num(volume * qty, 3) + " м³");
    });
  });
})();
