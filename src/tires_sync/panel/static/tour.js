/* «Обзор» (_tour.html): the page dimmed but the step's element (a hole with a frame), the window next to it with an arrow (below, above,
   right or left: where it fits), the page scrolled to the element; a resize or a scroll moves the hole and the window along. A phone: the
   window is a sheet at the bottom (at the top when the element is low on the screen). No element on the page now (a section the role
   does not see, a narrow screen): the window in the middle, no frame. «Далее»/«Назад», ←/→, Esc closes («Пропустить»).
   Without this script the tour still works (radio buttons and CSS). */
(function () {
  var root = document.querySelector("[data-tour-root]");
  if (!root || root.classList.contains("is-js")) return;          // none here, or already set up (a page with this script twice)
  var doc = document.documentElement, hole = root.querySelector(".tour-hole");
  var radios = Array.prototype.slice.call(root.querySelectorAll(".tour-radio"));
  var PHONE = parseInt(root.getAttribute("data-tour-phone"), 10) || 720, GAP = 14, EDGE = 12, PAD = 6;
  doc.classList.add("tour-js");
  root.classList.add("is-js");

  function phone() { return doc.clientWidth <= PHONE; }
  function current() { return root.querySelector(".tour-radio:checked"); }

  function find(pop) {
    var sel = (phone() && pop.getAttribute("data-tour-phone")) || pop.getAttribute("data-tour-sel"), el = null;
    try { el = document.querySelector(sel); } catch (e) { return null; }
    if (!el || !el.getClientRects().length) return null;               // not drawn (closed, hidden on this screen)
    var r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1 || r.right <= 0 || r.left >= doc.clientWidth) return null;   // a menu moved off the screen
    return getComputedStyle(el).visibility === "hidden" ? null : el;
  }

  function scrollTo(el, pop) {
    var r = el.getBoundingClientRect(), vh = doc.clientHeight;
    if (phone()) {                                    // a sheet takes the bottom: the element goes up (its scroll-margin keeps it under the header)
      if (r.top < 60 || r.bottom > vh - pop.offsetHeight - EDGE) el.scrollIntoView({block: "start", behavior: "auto"});
    } else if (r.top < EDGE || r.bottom > vh - EDGE) {
      el.scrollIntoView({block: r.height > vh / 2 ? "start" : "center", behavior: "auto"});
    }
  }

  var opened = false;                                 // «Далее»/«Назад» pressed at least once
  function place(scroll) {
    var radio = current();
    if (!radio) return;
    var pop = radio.nextElementSibling, el = find(pop);
    pop.classList.add("is-placed");
    pop.style.left = pop.style.top = "";
    if (el && !opened && !scroll) {                   // the first step does not move the page: an element out of the screen is not framed
      var at = el.getBoundingClientRect();
      if (at.bottom <= 0 || at.top >= doc.clientHeight) el = null;
    }
    if (!el) {                                        // nothing to show: the middle (a phone: the sheet), the page dimmed, no frame
      hole.classList.add("is-off");
      hole.style.left = hole.style.top = hole.style.width = hole.style.height = "";
      pop.setAttribute("data-side", phone() ? "sheet-bottom" : "center");
      return;
    }
    if (scroll) scrollTo(el, pop);
    var r = el.getBoundingClientRect(), vw = doc.clientWidth, vh = doc.clientHeight;
    hole.classList.remove("is-off");
    hole.style.left = (r.left - PAD) + "px";
    hole.style.top = (r.top - PAD) + "px";
    hole.style.width = (r.width + 2 * PAD) + "px";
    hole.style.height = (r.height + 2 * PAD) + "px";
    if (phone()) {
      pop.setAttribute("data-side", (r.top + r.bottom) / 2 > vh * 0.55 ? "sheet-top" : "sheet-bottom");
      return;
    }
    var w = pop.offsetWidth, h = pop.offsetHeight, out = r.bottom + GAP + PAD;
    var room = {bottom: vh - out - h >= EDGE, top: r.top - PAD - GAP - h >= EDGE,
                right: vw - (r.right + PAD + GAP) - w >= EDGE, left: r.left - PAD - GAP - w >= EDGE};
    var side = ["bottom", "top", "right", "left"].filter(function (s) { return room[s]; })[0];
    if (!side) side = vh - r.bottom > r.top ? "bottom" : "top";       // a tall element: the side with more room, kept on the screen
    function clamp(v, lo, hi) { return Math.max(lo, Math.min(v, hi)); }
    var left, top;
    if (side === "bottom" || side === "top") {
      left = clamp(r.left + r.width / 2 - w / 2, EDGE, vw - w - EDGE);
      top = side === "bottom" ? r.bottom + PAD + GAP : r.top - PAD - GAP - h;
      top = clamp(top, EDGE, vh - h - EDGE);
      pop.style.setProperty("--tour-ax", clamp(r.left + r.width / 2 - left, 20, w - 20) + "px");
    } else {
      top = clamp(r.top + r.height / 2 - h / 2, EDGE, vh - h - EDGE);
      left = side === "right" ? r.right + PAD + GAP : r.left - PAD - GAP - w;
      pop.style.setProperty("--tour-ay", clamp(r.top + r.height / 2 - top, 20, h - 20) + "px");
    }
    pop.setAttribute("data-side", side);
    pop.style.left = left + "px";
    pop.style.top = top + "px";
  }

  function show(first) {
    place(!first);                                    // the first step never moves the page (2026-12-26): only «Далее»/«Назад» do
    var radio = current(), focus = radio && radio.nextElementSibling.querySelector(".btn--primary");
    if (focus) focus.focus({preventScroll: true});
  }

  function go(step) {
    var i = radios.indexOf(current()) + step;
    if (i < 0 || i >= radios.length) return;
    radios[i].checked = true;
    opened = true;
    show();
  }

  function close() {                                  // Esc: as «Пропустить», without leaving the page
    var form = root.querySelector(".tour-radio:checked + .tour-pop form") || root.querySelector("form");
    if (form && window.fetch && window.FormData) {
      var data = new FormData(form);
      data.set("how", "skip");
      fetch(form.action, {method: "POST", body: data, credentials: "same-origin", redirect: "manual"}).catch(function () {});
    }
    root.parentNode.removeChild(root);
    doc.classList.remove("tour-js");
    window.removeEventListener("resize", moved);
    window.removeEventListener("scroll", moved, true);
    window.removeEventListener("keydown", keys, true);
  }

  // something open over the page (a window, a menu, the bell, a list of suggestions, the menu of a phone): its own Esc and arrows first
  var OPEN = ".modal-backdrop.is-open, details.menu[open], details.msel-box[open], #bell-pop:not([hidden]), .app.is-nav-open, " +
             ".suggest:not([hidden]) li:not(.s-empty), .shop-ms.is-open, .shop2-sheet:target, [data-order-panel].is-open";
  function ours(el) {                                 // the keys of the tour: when nothing else has the focus (the page, the tour itself)
    return !el || el === document.body || el === doc || root.contains(el);
  }

  function keys(e) {                                  // caught before the page's own listeners (capture): they may close what is open
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !ours(e.target)) return;
    if (document.querySelector(OPEN)) return;
    var radio = e.target && e.target.classList && e.target.classList.contains("tour-radio");
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !radio) {   // a focused radio moves by itself (its change)
      e.preventDefault(); go(e.key === "ArrowRight" ? 1 : -1);
    }
  }

  root.querySelectorAll("[data-tour-go]").forEach(function (label) {
    label.tabIndex = 0;
    label.setAttribute("role", "button");
    label.addEventListener("click", function (e) { e.preventDefault(); go(parseInt(label.getAttribute("data-tour-go"), 10)); });
    label.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); label.click(); }
    });
  });
  radios.forEach(function (radio) { radio.addEventListener("change", function () { opened = true; place(true); }); });   // the arrows on a focused radio
  var queued = false;
  function moved() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; if (root.parentNode) place(false); });
  }
  window.addEventListener("resize", moved);
  window.addEventListener("scroll", moved, true);    // the page and the menu (it scrolls on its own): the hole and the window follow
  window.addEventListener("keydown", keys, true);
  show(true);
})();
