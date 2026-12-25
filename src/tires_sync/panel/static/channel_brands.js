// «Каналы продаж → канал → Свои бренды» (the owner 2026-12-24): conveniences only — without them every box and field works by hand and every
// button goes through «было → станет» on the server. The search forgives case, spaces, hyphens, ё, Cyrillic typed for Latin and a typo.
(function () {
  function all(root, sel) { return [].slice.call(root.querySelectorAll(sel)); }
  var form = document.querySelector("[data-channel-brands]");
  if (!form) return;

  var CYR = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя".split("");
  var LAT = ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts",
    "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"];
  function norm(text) {
    var s = (text || "").toLowerCase(), out = "";
    for (var i = 0; i < s.length; i++) { var j = CYR.indexOf(s[i]); out += j >= 0 ? LAT[j] : s[i]; }
    return out.replace(/[^0-9a-z]+/g, "");
  }
  function lev(a, b) {
    var prev = [], cur, i, j;
    for (j = 0; j <= b.length; j++) prev[j] = j;
    for (i = 1; i <= a.length; i++) {
      cur = [i];
      for (j = 1; j <= b.length; j++) cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      prev = cur;
    }
    return prev[b.length];
  }

  // «Уже в этом канале»: search, «Включить все» / «Выключить все» (visible rows), ticks for «Задать наценку выбранным».
  var table = form.querySelector("[data-cb-table]");
  var picked = form.querySelector("[data-picked]");
  function recount() { if (picked && table) picked.textContent = all(table, "[data-pick]:checked").length; }
  if (table) {
    var rows = all(table, "[data-cb-row]");
    var search = form.querySelector("[data-cb-search]");
    if (search) search.addEventListener("input", function () {
      var q = norm(search.value);
      rows.forEach(function (r) { r.hidden = q && norm(r.getAttribute("data-cb-row")).indexOf(q) === -1; });
    });
    all(form, "[data-cb-all]").forEach(function (b) {
      b.addEventListener("click", function () {
        rows.forEach(function (r) { var c = r.querySelector("[data-cb-on]"); if (!r.hidden && c) c.checked = b.getAttribute("data-cb-all") === "1"; });
      });
    });
    all(table, "[data-pick]").forEach(function (c) { c.addEventListener("change", recount); });
    var pickAll = table.querySelector("[data-pick-all]");
    if (pickAll) pickAll.addEventListener("change", function () {
      rows.forEach(function (r) { if (!r.hidden) r.querySelector("[data-pick]").checked = pickAll.checked; });
      recount();
    });
    var pickNeed = form.querySelector("[data-pick-need]");
    if (pickNeed) pickNeed.addEventListener("click", function () {
      rows.forEach(function (r) { r.querySelector("[data-pick]").checked = r.hasAttribute("data-need"); });
      recount();
    });
    recount();                                     // the rows «новый, не сохранён» come ticked (2026-12-25)
  }

  // «+ Добавить бренды»: the live list of matches over both blocks; a tick in the list ticks the brand in its block.
  var items = all(form, "[data-add-item]").map(function (el) {
    var label = el.getAttribute("data-add-item");
    return { label: label, n: norm(label), base: norm(label.replace(/\s*\(.*\)\s*$/, "")), input: el.querySelector("[data-add]"), el: el };
  });
  var addCount = form.querySelector("[data-add-count]");
  function count() { if (addCount) addCount.textContent = items.filter(function (i) { return i.input.checked; }).length; }
  items.forEach(function (i) { i.input.addEventListener("change", count); });
  var find = form.querySelector("[data-brand-find]"), hits = form.querySelector("[data-brand-hits]");
  var list = hits && hits.querySelector("[data-hits-list]"), title = hits && hits.querySelector("[data-hits-title]");
  function lastPart() { var parts = find.value.split(/[,;]/); return parts[parts.length - 1]; }
  function score(item, q) {
    if (item.base === q || item.n === q) return 0;
    if (item.base.indexOf(q) === 0) return 1;
    if (item.n.indexOf(q) >= 0) return 2;
    if (q.length < 3) return -1;
    var d = Math.min(lev(q, item.base.slice(0, q.length)), lev(q, item.base));
    return d <= (q.length <= 5 ? 1 : 2) ? 3 + d : -1;
  }
  function matches(q) {
    return items.map(function (i) { return { i: i, s: score(i, q) }; }).filter(function (x) { return x.s >= 0; })
      .sort(function (a, b) { return a.s - b.s || a.i.label.localeCompare(b.i.label); });
  }
  function show() {
    var q = norm(lastPart());
    list.innerHTML = "";
    if (!q) { hits.hidden = true; return; }
    var found = matches(q), top = found.slice(0, 24);
    title.textContent = !found.length ? "Ничего похожего: проверьте название." :
      (found[0].s >= 3 ? "Точного совпадения нет — похожие названия:" : "Найдено: " + found.length + (found.length > top.length ? " (показаны первые " + top.length + ")" : "") + ". Отметьте нужные.");
    top.forEach(function (x) {
      var label = document.createElement("label"), box = document.createElement("input");
      label.className = "check";
      box.type = "checkbox";
      box.checked = x.i.input.checked;
      box.addEventListener("change", function () { x.i.input.checked = box.checked; count(); });
      label.appendChild(box);
      label.appendChild(document.createTextNode(" " + x.i.label + " "));
      var muted = document.createElement("span");
      muted.className = "muted";
      muted.textContent = x.i.el.querySelector(".muted") ? x.i.el.querySelector(".muted").textContent : "";
      label.appendChild(muted);
      list.appendChild(label);
    });
    hits.hidden = false;
  }
  if (find && hits) {
    find.addEventListener("input", show);
    find.addEventListener("keydown", function (e) {           // Enter ticks the best match instead of sending the form
      if (e.key !== "Enter") return;
      e.preventDefault();
      var found = matches(norm(lastPart()));
      if (found.length) { found[0].i.input.checked = true; count(); show(); }
    });
    form.addEventListener("submit", function () {
      // a name typed exactly: ticked; a part that was only a search for a brand already ticked: dropped; any other part stays —
      // the server answers what is near («похожие: …»)
      var keep = [];
      find.value.split(/[,;]/).forEach(function (part) {
        var q = norm(part);
        if (!q) return;
        var exact = items.filter(function (i) { return score(i, q) === 0; });
        if (exact.length) { exact.forEach(function (i) { i.input.checked = true; }); return; }
        if (items.some(function (i) { return i.input.checked && score(i, q) >= 0; })) return;
        keep.push(part.trim());
      });
      find.value = keep.join(", ");
    });
    if (find.value) show();
  }
  recount();
  count();
})();
