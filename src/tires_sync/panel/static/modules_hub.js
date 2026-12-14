// «Настройки → Модули» (modules_hub): the tabs and the search. Without the script the tabs are links (?tab=) and the server shows the chosen one.
// With it: a tab opens in place (the address keeps ?tab=), the search looks over every tab and shows the found rows under their tab's name.
(function () {
  var box = document.querySelector("[data-mh-search]");
  var none = document.querySelector("[data-mh-none]");
  var links = Array.prototype.slice.call(document.querySelectorAll("[data-mh-tab]"));
  var panels = Array.prototype.slice.call(document.querySelectorAll("[data-mh-panel]"));
  if (!panels.length) return;
  var active = (links.filter(function (a) { return a.classList.contains("is-active"); })[0] || links[0]).getAttribute("data-mh-tab");

  function counts() {                      // the «вкл N из M» of the tab, kept for the search («найдено N»)
    links.forEach(function (a) {
      var c = a.querySelector("[data-mh-count]");
      if (c && !c.hasAttribute("data-mh-base")) c.setAttribute("data-mh-base", c.textContent);
    });
  }

  function show(slug, keepUrl) {
    active = slug;
    links.forEach(function (a) {
      var on = a.getAttribute("data-mh-tab") === slug;
      a.classList.toggle("is-active", on);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    if (box && box.value.trim()) return apply();
    panels.forEach(function (p) { p.hidden = p.getAttribute("data-mh-panel") !== slug; });
    if (!keepUrl && window.history && history.replaceState) history.replaceState(null, "", "?tab=" + slug);
  }

  function apply() {
    var words = box ? box.value.toLowerCase().split(/\s+/).filter(Boolean) : [];
    var searching = words.length > 0, shown = 0;
    panels.forEach(function (panel) {
      var slug = panel.getAttribute("data-mh-panel"), inPanel = 0;
      panel.querySelectorAll("[data-mh-group]").forEach(function (group) {
        var left = 0;
        group.querySelectorAll("[data-mh-row]").forEach(function (row) {
          var text = row.getAttribute("data-mh-text") || "";
          var ok = words.every(function (w) { return text.indexOf(w) !== -1; });
          row.hidden = !ok;
          if (ok) left++;
        });
        group.hidden = left === 0;
        inPanel += left;
      });
      panel.hidden = searching ? inPanel === 0 : slug !== active;
      if (searching) shown += inPanel;
      var link = links.filter(function (a) { return a.getAttribute("data-mh-tab") === slug; })[0];
      if (link) {
        var c = link.querySelector("[data-mh-count]");
        if (c) c.textContent = searching ? "найдено " + inPanel : c.getAttribute("data-mh-base");
        link.classList.toggle("mh-found", searching && inPanel > 0);
      }
    });
    if (none) none.hidden = !searching || shown !== 0;
  }

  counts();
  links.forEach(function (a) {
    a.addEventListener("click", function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      if (box && box.value) { box.value = ""; }
      show(a.getAttribute("data-mh-tab"));
      apply();
    });
  });
  if (box) { box.addEventListener("input", apply); if (box.value) apply(); }   // the browser may bring the text back («Назад»)
  // a link to a row (#m-…) without ?tab=: open the tab of that row
  var hash = location.hash && document.getElementById(location.hash.slice(1));
  if (hash) {
    var panel = hash.closest("[data-mh-panel]");
    if (panel && panel.getAttribute("data-mh-panel") !== active) show(panel.getAttribute("data-mh-panel"), true);
    hash.scrollIntoView();
  }
})();
