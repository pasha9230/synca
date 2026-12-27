// «Новый вид» of the office's «Заказы» (lane port-office-orders): the selection of «Список» with its side panel, and the columns of the
// order's card (variant C) — fold, widen by the border, back to the default; the layout is the person's own (POST /orders/card/layout).
// Without this script the pages still work: the forms of the panel need the ids it puts in, the card shows its three columns as saved.
(function () {
  "use strict";

  // 1) «Список»: a checkbox per row (every row of an order is the order), «все на странице», the side panel with what is selected
  var wrap = document.querySelector("[data-bulk-wrap]");
  if (wrap) {
    var panel = wrap.querySelector("[data-bulk]"), all = wrap.querySelector("[data-sel-all]"), hint = wrap.querySelector("[data-bulk-hint]");
    var boxes = Array.prototype.slice.call(wrap.querySelectorAll("[data-sel]"));
    var money = function (n) { return n.toLocaleString("ru-RU", {maximumFractionDigits: 0}) + " ₽"; };
    var chosen = function () {
      var seen = {}, out = [];
      boxes.forEach(function (b) { if (b.checked && !seen[b.dataset.sel]) { seen[b.dataset.sel] = 1; out.push(b); } });
      return out;
    };
    var draw = function () {
      var picked = chosen(), ids = picked.map(function (b) { return b.dataset.sel; });
      boxes.forEach(function (b) { var tr = b.closest("tr"); if (tr) tr.classList.toggle("is-sel", b.checked); });
      if (all) { all.checked = picked.length > 0 && ids.length === new Set(boxes.map(function (b) { return b.dataset.sel; })).size; all.indeterminate = picked.length > 0 && !all.checked; }
      if (!panel) return;
      panel.hidden = !picked.length;
      if (hint) hint.hidden = !!picked.length;
      panel.querySelectorAll("[data-bulk-n]").forEach(function (n) { n.textContent = String(picked.length); });
      panel.querySelectorAll("[data-bulk-ids]").forEach(function (box) {
        box.textContent = "";
        ids.forEach(function (id) { var i = document.createElement("input"); i.type = "hidden"; i.name = "id"; i.value = id; box.appendChild(i); });
      });
      var xls = panel.querySelector("[data-bulk-xls]");
      if (xls) xls.href = "/orders/export.xlsx?ids=" + ids.join(",") + (xls.getAttribute("data-bulk-f") ? "&f=" + xls.getAttribute("data-bulk-f") : "");   // the funnel of the page: «B2B» too
      var sum = panel.querySelector("[data-bulk-sum]");
      if (sum) sum.textContent = money(picked.reduce(function (a, b) { return a + (parseFloat(b.dataset.sum) || 0); }, 0));
      var list = panel.querySelector("[data-bulk-list]");
      list.textContent = "";
      picked.forEach(function (b) {
        var li = document.createElement("li"), main = document.createElement("div"), top = document.createElement("div"), cli = document.createElement("span");
        var stage = document.createElement("span"), x = document.createElement("button");
        main.className = "o2-bl-main";
        top.innerHTML = "<b></b> <span class=\"muted small\"></span>";
        top.querySelector("b").textContent = b.dataset.wm ? "№ " + b.dataset.wm : "№ WebMIM ещё нет";
        top.querySelector("span").textContent = "внутр. " + b.dataset.sel;
        cli.className = "o2-bl-cli"; cli.textContent = b.dataset.client || "";
        stage.className = "o2-stage"; stage.style.setProperty("--c", b.dataset.stageColor || "var(--stage-other)"); stage.textContent = b.dataset.stageName || "";
        x.type = "button"; x.className = "icon-btn"; x.title = "Убрать из выбора"; x.setAttribute("aria-label", "Убрать из выбора"); x.textContent = "×";
        x.addEventListener("click", function () { mark(b.dataset.sel, false); draw(); });
        var second = document.createElement("div");
        second.className = "o2-bl-row"; second.appendChild(cli); second.appendChild(stage);
        main.appendChild(top); main.appendChild(second); li.appendChild(main); li.appendChild(x); list.appendChild(li);
      });
    };
    var mark = function (id, on) { boxes.forEach(function (b) { if (b.dataset.sel === id) b.checked = on; }); };
    boxes.forEach(function (b) { b.addEventListener("change", function () { mark(b.dataset.sel, b.checked); draw(); }); });
    if (all) all.addEventListener("change", function () { boxes.forEach(function (b) { b.checked = all.checked; }); draw(); });
    var none = panel && panel.querySelector("[data-bulk-none]");
    if (none) none.addEventListener("click", function () { boxes.forEach(function (b) { b.checked = false; }); draw(); });
    draw();                                                       // after «Назад» the browser may keep the ticks
  }

  // 2) The card: the three columns («Заказ», «Лента», «Чат Авито»)
  var body = document.querySelector("[data-ccs]");
  if (body) {
    var DEFAULT = {w: [1.15, 1, 0.85], off: [false, false, false]};
    var layout;
    try { layout = JSON.parse(body.dataset.layout); } catch (e) { layout = JSON.parse(JSON.stringify(DEFAULT)); }
    var cols = Array.prototype.slice.call(body.querySelectorAll("[data-cc]"));
    var splits = Array.prototype.slice.call(body.querySelectorAll("[data-split]"));
    var timer = null;
    var save = function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var data = new FormData();
        data.append("csrf", body.dataset.csrf); data.append("layout", JSON.stringify(layout));
        fetch("/orders/card/layout", {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}}).catch(function () {});
      }, 400);
    };
    var near = function (i) {                                  // the border i moves the nearest open columns on its two sides
      var a = i, b = i + 1;
      while (a >= 0 && layout.off[a]) a--;
      while (b < 3 && layout.off[b]) b++;
      return a >= 0 && b < 3 ? [a, b] : null;
    };
    var apply = function () {
      cols.forEach(function (col, i) {
        col.classList.toggle("is-off", !!layout.off[i]);
        col.style.setProperty("--w", String(layout.w[i]));
        col.querySelectorAll("[data-cc-toggle]").forEach(function (b) { b.setAttribute("aria-expanded", layout.off[i] ? "false" : "true"); });
        var strip = col.querySelector(".o2c-strip");               // the strip shows while the column is folded: it opens it (expanded «false»)
        if (strip) strip.setAttribute("aria-expanded", "false");
      });
      splits.forEach(function (s, i) { s.classList.toggle("is-idle", !near(i)); });
    };
    body.addEventListener("click", function (e) {
      var t = e.target.closest && e.target.closest("[data-cc-toggle]");
      if (!t) return;
      var i = +t.dataset.ccToggle, off = !layout.off[i];
      if (off && layout.off.filter(function (x) { return !x; }).length === 1) return;    // one column stays open
      layout.off[i] = off; apply(); save();
    });
    var reset = document.querySelector("[data-cc-reset]");
    if (reset) reset.addEventListener("click", function () { layout = JSON.parse(JSON.stringify(DEFAULT)); apply(); save(); });
    splits.forEach(function (s, i) {
      s.addEventListener("dblclick", function () { var p = near(i); if (!p) return; layout.w[p[0]] = DEFAULT.w[p[0]]; layout.w[p[1]] = DEFAULT.w[p[1]]; apply(); save(); });
      s.addEventListener("keydown", function (e) {                // ← → widen by the keyboard
        var p = near(i); if (!p || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
        e.preventDefault();
        var d = e.key === "ArrowLeft" ? -0.05 : 0.05, a = layout.w[p[0]] + d, b = layout.w[p[1]] - d;
        if (a < 0.2 || b < 0.2) return;
        layout.w[p[0]] = +a.toFixed(3); layout.w[p[1]] = +b.toFixed(3); apply(); save();
      });
      s.addEventListener("pointerdown", function (e) {
        var p = near(i); if (!p) return;
        e.preventDefault();
        var A = cols[p[0]], B = cols[p[1]], startX = e.clientX, wa = A.getBoundingClientRect().width, wb = B.getBoundingClientRect().width;
        var share = layout.w[p[0]] + layout.w[p[1]];
        s.classList.add("is-drag"); body.classList.add("is-dragging");
        if (s.setPointerCapture) s.setPointerCapture(e.pointerId);
        var move = function (ev) {
          var dx = ev.clientX - startX, na = Math.max(wa + dx, 120), nb = Math.max(wb - dx, 120);
          var a = share * na / (na + nb), b = share - a;
          if (a < 0.2 || b < 0.2 || a > 5 || b > 5) return;
          layout.w[p[0]] = +a.toFixed(3); layout.w[p[1]] = +b.toFixed(3); apply();
        };
        var up = function () {
          s.classList.remove("is-drag"); body.classList.remove("is-dragging");
          s.removeEventListener("pointermove", move); s.removeEventListener("pointerup", up); s.removeEventListener("pointercancel", up);
          save();
        };
        s.addEventListener("pointermove", move); s.addEventListener("pointerup", up); s.addEventListener("pointercancel", up);
      });
    });
    apply();
  }

  // 2a) The head of the order: the strip of the stages shows the current one (the strip moves, never the page); a press of the head shows
  //     at once that it went (its buttons stand outside of the window's form, app.js marks only those inside); «Назад» frees them
  var steps = document.querySelector("[data-steps]"), now = steps && steps.querySelector("[aria-current]");
  if (now) steps.scrollLeft = now.offsetLeft - (steps.clientWidth - now.offsetWidth) / 2;
  var headButtons = function () { return document.querySelectorAll('[data-order-head] button[form="ow-main"]'); };
  document.addEventListener("submit", function (e) {
    if (e.target.id === "ow-main" && !e.defaultPrevented) headButtons().forEach(function (b) { b.setAttribute("aria-busy", "true"); });
  });
  window.addEventListener("pageshow", function (e) { if (e.persisted) headButtons().forEach(function (b) { b.removeAttribute("aria-busy"); }); });

  // 3) The card's «Лента»: Все / Заметки / Этапы / Чат / Система
  var tabs = document.querySelector("[data-feed-tabs]"), feed = document.querySelector("[data-feed]");
  if (tabs && feed) {
    tabs.addEventListener("click", function (e) {
      var t = e.target.closest && e.target.closest("[data-feed-tab]");
      if (!t) return;
      var kind = t.dataset.feedTab;
      tabs.querySelectorAll("[data-feed-tab]").forEach(function (b) { var on = b === t; b.classList.toggle("is-on", on); b.setAttribute("aria-selected", on ? "true" : "false"); });
      feed.querySelectorAll("li[data-kind]").forEach(function (li) { li.hidden = !!kind && li.dataset.kind !== kind; });
    });
  }
})();
// 4) «Доска» wider than the window (the owner's mockup 2026-12-26): it scrolls sideways by itself, so the heads of the stages are kept at the top of
//    the window here (position:sticky does not work in a box that scrolls), and its scroll bar stays at the bottom of the window, not under the last card.
(function () {
  var board = document.querySelector(".o2-board");
  if (!board || !window.matchMedia) return;
  var wide = window.matchMedia("(min-width: 761px)"), bar = document.createElement("div"), inner = document.createElement("div");
  bar.className = "o2-board-bar"; bar.setAttribute("aria-hidden", "true"); bar.tabIndex = -1;
  bar.appendChild(inner);
  board.parentNode.insertBefore(bar, board.nextSibling);
  var top = document.querySelector(".topbar");                                 // a tablet: it stays at the top of the window, the heads stand under it
  var heads = function () {
    var under = top && getComputedStyle(top).position === "sticky" ? Math.max(0, top.getBoundingClientRect().bottom) : 0;
    var box = board.getBoundingClientRect(), y = wide.matches ? Math.min(Math.max(0, under - box.top - 1), Math.max(0, box.height - 120)) : 0;
    board.style.setProperty("--o2-head-y", y + "px"); board.classList.toggle("is-stuck", y > 0);
  };
  // The board moves the bar and the bar moves the board. The scroll event of a written place comes a frame later: answered, it would pull the
  // other one back and brake a gesture, a smooth scroll and the scroll of a dragged card. So the place written is remembered and not answered.
  var wrote = {board: null, bar: null};
  var follow = function (from, to, name, other) {
    if (wrote[name] !== null && Math.abs(from.scrollLeft - wrote[name]) < 1) return;
    wrote[name] = null;
    to.scrollLeft = from.scrollLeft;
    wrote[other] = to.scrollLeft;
  };
  var fit = function () {
    var on = wide.matches && board.scrollWidth > board.clientWidth + 1;
    inner.style.width = board.scrollWidth + "px";
    bar.classList.toggle("is-on", on); board.classList.toggle("has-bar", on);
    if (on) { bar.scrollLeft = board.scrollLeft; wrote.bar = bar.scrollLeft; }
    heads();
  };
  board.addEventListener("scroll", function () { if (bar.classList.contains("is-on")) follow(board, bar, "board", "bar"); });
  bar.addEventListener("scroll", function () { if (bar.classList.contains("is-on")) follow(bar, board, "bar", "board"); });
  document.addEventListener("scroll", heads, {capture: true, passive: true});
  window.addEventListener("resize", fit);
  window.addEventListener("load", fit);
  if (window.ResizeObserver) new ResizeObserver(fit).observe(board);           // the menu folds, the filters open
  board.addEventListener("click", function (e) {                               // a stage unfolded at the edge comes into sight: the board moves, not the page
    var head = e.target.closest && e.target.closest("[data-fold-toggle]");
    if (!head || !wide.matches) return;
    requestAnimationFrame(function () {
      fit();
      var a = head.closest(".col").getBoundingClientRect(), b = board.getBoundingClientRect();
      if (a.right > b.right) board.scrollLeft += a.right - b.right; else if (a.left < b.left) board.scrollLeft -= b.left - a.left;
    });
  });
  fit();
})();
// «Заказы»: «Фильтры» opens and hides the rest of the filters (the owner 08.11; the prototype of the audit).
(function () {
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest ? ev.target.closest("[data-filters-toggle]") : null;
    if (!b) return;
    var open = b.closest("form").classList.toggle("is-open");
    b.setAttribute("aria-expanded", open ? "true" : "false");
  });
})();
