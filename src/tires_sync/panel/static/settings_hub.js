/* The search of «Настройки» as you type (settings_hub): the index of what the person may open comes from /settings/search.json once;
   without the script the form opens /settings/search. Enter opens the first hit, Esc closes, arrows move. */
(function () {
  var form = document.querySelector("[data-hub-search]");
  if (!form) return;
  var input = form.querySelector("[data-hub-q]"), drop = form.querySelector("[data-hub-drop]"), index = null, loading = false, on = -1;
  function norm(s) { return (s || "").toLowerCase().replace(/ё/g, "е"); }
  function load(then) {
    if (index) return then();
    if (loading) return;
    loading = true;
    fetch("/settings/search.json", {credentials: "same-origin"}).then(function (r) { return r.ok ? r.json() : []; })
      .then(function (rows) { index = rows; loading = false; then(); }).catch(function () { loading = false; });
  }
  function hits() { return drop.querySelectorAll(".st-hit"); }
  function show() {
    var words = norm(input.value).split(/\s+/).filter(Boolean);
    drop.textContent = "";
    on = -1;
    if (!words.length) { drop.hidden = true; return; }
    var first = [], rest = [];
    index.forEach(function (row) {
      var title = norm(row.title), all = title + " " + norm(row.where + " " + row.words);
      if (words.every(function (w) { return all.indexOf(w) >= 0; })) (words.every(function (w) { return title.indexOf(w) >= 0; }) ? first : rest).push(row);
    });
    var found = first.concat(rest).slice(0, 12);
    var head = document.createElement("div");
    head.className = "small muted";
    head.textContent = found.length ? "Найдено " + (first.length + rest.length) : "Ничего не нашлось";
    drop.appendChild(head);
    found.forEach(function (row) {
      var a = document.createElement("a"), b = document.createElement("b"), small = document.createElement("small");
      a.className = "st-hit"; a.href = row.href; b.textContent = row.title; small.textContent = row.where;
      a.appendChild(b); a.appendChild(small); drop.appendChild(a);
    });
    drop.hidden = false;
  }
  input.addEventListener("input", function () { load(show); });
  input.addEventListener("focus", function () { if (input.value) load(show); });
  input.addEventListener("keydown", function (e) {
    var list = hits();
    if (e.key === "Escape") { drop.hidden = true; return; }
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && list.length) {
      e.preventDefault();
      on = (on + (e.key === "ArrowDown" ? 1 : list.length - 1)) % list.length;
      list.forEach(function (a, i) { a.classList.toggle("is-on", i === on); });
    }
    if (e.key === "Enter" && !drop.hidden && list.length) { e.preventDefault(); window.location.href = list[on >= 0 ? on : 0].href; }
  });
  document.addEventListener("click", function (e) { if (!form.contains(e.target)) drop.hidden = true; });
})();
