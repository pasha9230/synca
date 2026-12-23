/* «Найти» in the top bar (the owner 2026-12-23, the navigation, step 2): Ctrl+K (⌘K) puts the cursor in the field; as you type, the
   list under it shows the actions, the pages, the settings (nav_catalog) and the orders, clients, chats, positions (/search.json) — only
   what the person may open, the server decides. Arrows move, Enter opens the chosen one (nothing chosen: the page /search), Esc closes.
   Without the script the form opens /search. The list lies over the page: nothing below it moves. */
(function () {
  "use strict";
  var form = document.querySelector("[data-navq]");
  if (!form) return;
  var input = form.querySelector("[data-navq-in]"), drop = form.querySelector("[data-navq-drop]");
  var timer = 0, asked = 0, on = -1;

  function hits() { return drop.querySelectorAll(".navq-hit"); }
  function close() { drop.hidden = true; on = -1; input.setAttribute("aria-expanded", "false"); }
  function mark() { hits().forEach(function (a, i) { a.classList.toggle("is-on", i === on); if (i === on) a.scrollIntoView({block: "nearest"}); }); }

  function line(text, cls) {
    var d = document.createElement("div");
    d.className = cls; d.textContent = text;
    return d;
  }

  function show(answer, q) {
    drop.textContent = "";
    on = -1;
    var groups = (answer && answer.groups) || [];
    if (!groups.length) drop.appendChild(line("Ничего не нашли", "navq-none"));
    groups.forEach(function (g) {
      drop.appendChild(line(g.title, "navq-h"));
      g.items.forEach(function (it) {
        var a = document.createElement("a"), b = document.createElement("b");
        a.className = "navq-hit"; a.href = it.url; b.textContent = it.title; a.appendChild(b);
        if (it.subtitle) { var s = document.createElement("small"); s.textContent = it.subtitle; a.appendChild(s); }
        drop.appendChild(a);
      });
    });
    var all = document.createElement("a");
    all.className = "navq-all"; all.href = "/search?q=" + encodeURIComponent(q); all.textContent = "Все результаты · Enter";
    drop.appendChild(all);
    drop.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function ask() {
    var q = input.value.trim(), mine = ++asked;
    if (q.length < 2 && !/\d/.test(q)) { close(); return; }
    fetch("/search.json?q=" + encodeURIComponent(q), {credentials: "same-origin", headers: {"Accept": "application/json"}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (answer) { if (mine === asked && answer) show(answer, q); })
      .catch(function () {});
  }

  input.setAttribute("aria-expanded", "false");
  input.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(ask, 250); });
  input.addEventListener("focus", function () { if (input.value.trim() && drop.hidden) ask(); });
  input.addEventListener("keydown", function (e) {
    var list = hits();
    if (e.key === "Escape") { if (!drop.hidden) { close(); } else { input.blur(); } return; }
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && list.length && !drop.hidden) {
      e.preventDefault();
      on = (on + (e.key === "ArrowDown" ? 1 : list.length - 1 + (on < 0 ? 1 : 0))) % list.length;
      mark();
    }
    if (e.key === "Enter" && !drop.hidden && on >= 0 && list[on]) { e.preventDefault(); window.location.href = list[on].href; }
  });
  document.addEventListener("click", function (e) { if (!form.contains(e.target)) close(); });
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === "k" || e.key === "K" || e.key === "л" || e.key === "Л")) {
      e.preventDefault();
      input.focus();
      input.select();
    }
  });
})();
