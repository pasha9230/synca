/* «Шинный калькулятор» of the client (/shop/calc): the result anew on each change of a list, without sending the form. The same
   formulas and words as tirecalc.py (the site's lib/tirecalc.ts); without this script the form goes to the server and it counts.
   Only our own script of /static (the CSP of the page). */
(function () {
  "use strict";
  var root = document.querySelector("[data-calc]");
  if (!root) return;
  var form = root.querySelector("[data-calc-form]");
  var OK = 1.5, ACCEPTABLE = 3, SPEEDS = [60, 90, 110];
  var VERDICT = {
    ok: "Оптимально: разница в пределах 1,5%",
    acceptable: "Допустимо: 1,5–3%, проверьте зазоры в арках",
    bad: "Не рекомендуется: больше 3% — спидометр, ABS и ESP будут ошибаться"
  };

  function fmt(x, min, max) { return x.toLocaleString("ru-RU", { minimumFractionDigits: min, maximumFractionDigits: max }); }
  function n1(x) { return fmt(x, 1, 1); }
  function n0(x) { return fmt(Math.round(x), 0, 0); }
  function nd(x) { return fmt(x, 0, 1); }
  function signed(x, f) { f = f || n1; return Math.abs(x) < 0.05 ? "0" : (x > 0 ? "+" : "−") + f(Math.abs(x)); }
  function half(x) { return Math.round(x * 2) / 2; }

  function geometry(w, p, d) {
    var rim = d * 25.4, outer = rim + (2 * w * p) / 100, circ = Math.PI * outer;
    return { sidewall: (outer - rim) / 2, rim: rim, outer: outer, circ: circ, revs: 1000000 / circ,
             rimWidth: [half((w * 0.7) / 25.4), half((w * 0.85) / 25.4)] };
  }
  function val(name) { return +form.elements[name].value; }
  function set(sel, text) { var el = root.querySelector(sel); if (el) el.textContent = text; }

  function update() {
    var a = [val("aw"), val("ap"), val("ad")], b = [val("bw"), val("bp"), val("bd")];
    var ga = geometry(a[0], a[1], a[2]), gb = geometry(b[0], b[1], b[2]);
    var ratio = gb.outer / ga.outer, diff = (ratio - 1) * 100, abs = Math.abs(diff);
    var verdict = abs <= OK ? "ok" : abs <= ACCEPTABLE ? "acceptable" : "bad";
    var aName = a[0] + "/" + a[1] + " R" + a[2], bName = b[0] + "/" + b[1] + " R" + b[2];
    var clear = signed((gb.outer - ga.outer) / 2);
    var v = root.querySelector("[data-calc-verdict]");
    v.className = "shop-calc-verdict shop-calc-" + verdict;
    set("[data-calc-bname]", bName); set("[data-calc-bname2]", bName); set("[data-calc-aname]", aName);
    set("[data-calc-diff]", signed(diff)); set("[data-calc-vtext]", VERDICT[verdict]);
    SPEEDS.forEach(function (shown, i) {
      var real = shown * ratio;
      set('[data-calc-speed="' + i + '"]', n1(real) + " км/ч");
      set('[data-calc-sdelta="' + i + '"]', signed(real - shown));
    });
    set("[data-calc-clear]", clear); set("[data-calc-clear2]", clear + " мм");
    var rimA = ga.rimWidth.map(nd).join("–"), rimB = gb.rimWidth.map(nd).join("–");
    set("[data-calc-rima]", rimA); set("[data-calc-rima2]", rimA); set("[data-calc-rimb]", rimB); set("[data-calc-rimb2]", rimB);
    [[a[0], b[0], n0], [ga.sidewall, gb.sidewall, n1], [ga.rim, gb.rim, n1], [ga.outer, gb.outer, n1], [ga.circ, gb.circ, n1], [ga.revs, gb.revs, n1]]
      .forEach(function (r, i) {
        var cells = root.querySelectorAll('[data-calc-row="' + i + '"] td');
        if (cells.length < 4) return;
        cells[1].textContent = r[2](r[0]); cells[2].textContent = r[2](r[1]); cells[3].textContent = signed(r[1] - r[0], r[2]);
      });
    var link = root.querySelector("[data-calc-catalog]");
    if (link) link.setAttribute("href", "/shop?w=" + b[0] + "&h=" + b[1] + "&d=" + b[2]);
    var q = "?aw=" + a[0] + "&ap=" + a[1] + "&ad=" + a[2] + "&bw=" + b[0] + "&bp=" + b[1] + "&bd=" + b[2];
    if (window.history && history.replaceState) history.replaceState(null, "", "/shop/calc" + q);   // the address keeps the sizes
  }

  form.addEventListener("change", update);
  form.addEventListener("submit", function (e) { e.preventDefault(); update(); });
})();
