// «Подключения → Авито → аккаунт» (the owner 2026-12-04): the blocks of the page in tabs. Only shows and hides: every form, field and
// address of a form is the page's own, as before. Without this file every tab is open one under another, as the page was.
// The tab: the address (#tab-ads) first, then a link to a block of the page (#stock, #responsible after «Сохранить»: its tab opens),
// then the tab chosen last on this page (sessionStorage: «Сохранить» comes back without an anchor), else «Основное».
(function () {
  var root = document.querySelector("[data-acc-page]");
  if (!root) return;
  var tabs = [].slice.call(root.querySelectorAll("[data-acc-tab]"));
  var panes = [].slice.call(root.querySelectorAll("[data-acc-pane]"));
  var search = root.querySelector("[data-acc-search]"), empty = root.querySelector("[data-acc-empty]");
  var bar = root.querySelector("[data-acc-tabs]");
  var KEY = "acc-tab:" + window.location.pathname, current = null;
  function known(name) { return panes.some(function (p) { return p.getAttribute("data-acc-pane") === name; }); }
  function remember(name) { try { sessionStorage.setItem(KEY, name); } catch (e) { /* private mode: «Основное» next time */ } }
  function stored() { try { return sessionStorage.getItem(KEY); } catch (e) { return null; } }
  function show(name) {
    current = name;
    panes.forEach(function (p) { p.hidden = p.getAttribute("data-acc-pane") !== name; });
    tabs.forEach(function (t) {
      var on = t.getAttribute("data-acc-tab") === name;
      t.classList.toggle("is-active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      if (on && bar.scrollWidth > bar.clientWidth) bar.scrollLeft = Math.max(0, t.offsetLeft - bar.offsetLeft - 16);   // a phone: the chosen tab in sight
    });
    remember(name);
  }
  function fromHash() {                                     // {tab, el}: which tab the anchor of the address opens; null: none of this page
    var id = decodeURIComponent(window.location.hash.slice(1));
    if (!id) return null;
    if (id.indexOf("tab-") === 0 && known(id.slice(4))) return {tab: id.slice(4), el: null};
    var el = document.getElementById(id), pane = el && el.closest("[data-acc-pane]");
    return pane ? {tab: pane.getAttribute("data-acc-pane"), el: el} : null;
  }
  function reveal(el) {                                     // a block inside a folded part (#price-push): open the part, then go there
    for (var d = el && el.parentElement; d; d = d.parentElement) if (d.tagName === "DETAILS") d.open = true;
    if (el) el.scrollIntoView({block: "start"});
  }
  function clearSearch() {
    if (!search || !search.value) return;
    search.value = "";
    filter();
  }
  function go(hit) {
    clearSearch();
    show(hit.tab);
    if (hit.el) reveal(hit.el);
  }

  root.classList.add("acc-js");
  var first = fromHash(), last = stored();
  show(first ? first.tab : (last && known(last) ? last : panes[0].getAttribute("data-acc-pane")));
  if (first && first.el) {
    var target = first.el;
    for (var d = target.parentElement; d; d = d.parentElement) if (d.tagName === "DETAILS") d.open = true;
    window.addEventListener("load", function () { if (window.location.hash.slice(1) === target.id) target.scrollIntoView({block: "start"}); });
  }
  // the address shows the tab — only after the page has put its place back (app.js 13d keeps the place unless there is an anchor)
  window.addEventListener("load", function () {
    if (!window.location.hash) history.replaceState(history.state, "", "#tab-" + current);
  });

  document.addEventListener("click", function (e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    var a = e.target.closest && e.target.closest('a[href^="#tab-"]');
    if (!a) return;
    var name = a.getAttribute("href").slice(5);
    if (!known(name)) return;
    e.preventDefault();                                     // no jump: the page stays where it is
    clearSearch();
    show(name);
    history.replaceState(history.state, "", "#tab-" + name);
    if (!a.hasAttribute("data-acc-tab")) {                  // a card of the top block: bring the tabs into sight
      var top = bar.getBoundingClientRect().top;
      if (top < 0 || top > window.innerHeight * 0.6) bar.scrollIntoView({block: "start"});
    }
  });
  window.addEventListener("hashchange", function () { var hit = fromHash(); if (hit) go(hit); });
  bar.addEventListener("keydown", function (e) {    // ← → between the tabs
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    var i = tabs.findIndex(function (t) { return t.getAttribute("data-acc-tab") === current; });
    var next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    e.preventDefault();
    show(next.getAttribute("data-acc-tab"));
    history.replaceState(history.state, "", "#tab-" + current);
    next.focus();
  });

  function matches(block, words) {                         // the words in the text of a block, its hints and the placeholders of its fields
    if (!words.length) return true;
    var text = (block.textContent + " " + [].slice.call(block.querySelectorAll("[placeholder],[aria-label],[data-tip]")).map(function (el) {
      return (el.getAttribute("placeholder") || "") + " " + (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("data-tip") || "");
    }).join(" ")).toLowerCase().replace(/ё/g, "е");
    return words.every(function (w) { return text.indexOf(w) >= 0; });
  }
  function filter() {                                       // the blocks of every tab with the words; empty field: the chosen tab again
    var words = (search.value || "").toLowerCase().replace(/ё/g, "е").split(/\s+/).filter(Boolean);
    root.classList.toggle("acc-searching", words.length > 0);
    var found = 0;
    panes.forEach(function (p) {
      var any = false;
      [].slice.call(p.children).forEach(function (block) {
        if (block.hasAttribute("data-acc-title")) return;
        var hit = matches(block, words);
        block.classList.toggle("acc-miss", !hit);
        if (block.tagName === "DETAILS") {                  // a folded part: open it and show only its blocks with the words
          var inner = [].slice.call(block.querySelectorAll(":scope > section")), some = inner.filter(function (b) { return matches(b, words); });
          inner.forEach(function (b) { b.classList.toggle("acc-miss", hit && some.length > 0 && some.indexOf(b) < 0); });   // only its title: all
          if (hit && words.length) block.open = true;
        }
        if (hit && words.length) any = true;
      });
      if (words.length) { p.hidden = !any; if (any) found++; }
    });
    if (!words.length) show(current);
    if (empty) empty.hidden = !words.length || found > 0;
  }
  if (search) search.addEventListener("input", filter);
})();

// The tab «Бренды» (the owner 2026-12-07): a search over the brands and «Все» / «Никакие» for the shown ones. Without it the list is
// as it is and every box is ticked by hand; saving goes through the window «было → станет» either way.
(function () {
  var form = document.querySelector("[data-acc-brands]");
  if (!form) return;
  var rows = [].slice.call(form.querySelectorAll("[data-brand-row]"));
  var search = form.querySelector("[data-brand-search]"), none = form.querySelector("[data-brand-none]");
  if (search) search.addEventListener("input", function () {
    var q = search.value.trim().toLowerCase(), shown = 0;
    rows.forEach(function (r) { var on = !q || r.getAttribute("data-brand-row").indexOf(q) !== -1; r.hidden = !on; if (on) shown++; });
    if (none) none.hidden = shown > 0;
  });
  [].slice.call(form.querySelectorAll("[data-brand-all]")).forEach(function (b) {
    b.addEventListener("click", function () {
      var on = b.getAttribute("data-brand-all") === "1";
      rows.forEach(function (r) { if (!r.hidden) r.querySelector("input[type=checkbox]").checked = on; });
    });
  });
})();
