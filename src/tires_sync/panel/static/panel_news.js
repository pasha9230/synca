/* «Новости для панелей» (_panel_news.html): the window of the office's news on the panel of a point, a client, a driver.
   Opens by itself once a page: the news not closed yet, one at a time. Not over the tour, an open window, the chat, an error or a form already
   changed: then the next page asks again. The cross and Esc close the window and what was looked at, for good (the server remembers by the
   login); a press on [data-news-open] (the bell) opens that news again. data-marks="0" — «Работать как …»: nothing is sent, the tab
   remembers. Without <dialog> or this script: the bell leads to /panel-news. */
(function () {
  "use strict";
  var win = document.querySelector("dialog[data-panel-news]");
  if (!win || !win.showModal || win.hasAttribute("data-ready")) return;
  win.setAttribute("data-ready", "");
  var all = Array.prototype.slice.call(win.querySelectorAll("[data-pn]")), scroll = win.querySelector("[data-pn-scroll]"),
      num = win.querySelector("[data-pn-n]"), nav = win.querySelector("[data-pn-nav]"), prev = win.querySelector("[data-pn-prev]"),
      next = win.querySelector("[data-pn-next]"), until = win.querySelector("[data-pn-until]");
  var marks = win.getAttribute("data-marks") === "1", KEY = "panel-news:" + win.getAttribute("data-key");
  var queue = [], at = 0, looked = [];

  function closedHere() { try { return JSON.parse(sessionStorage.getItem(KEY)) || []; } catch (e) { return []; } }
  function mark(el) { return el.getAttribute("data-pn") + ":" + el.getAttribute("data-round"); }
  function fresh(el) { return el.getAttribute("data-fresh") === "1" && closedHere().indexOf(mark(el)) < 0; }
  function tell(id, round, what) {
    if (!marks) return;
    fetch("/panel-news/" + id + "/" + what, {method: "POST", credentials: "same-origin", keepalive: true,
      headers: {"Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "fetch"},
      body: "csrf=" + encodeURIComponent(win.getAttribute("data-csrf")) + "&round=" + encodeURIComponent(round)}).catch(function () {});
  }
  function show(i) {
    at = i;
    var el = queue[i];
    all.forEach(function (a) { a.hidden = a !== el; });
    until.textContent = el.getAttribute("data-until");
    num.hidden = nav.hidden = queue.length < 2;
    num.textContent = (i + 1) + " из " + queue.length;
    prev.disabled = i === 0;
    next.disabled = i === queue.length - 1;
    scroll.scrollTop = 0;
    if (looked.indexOf(el) < 0) { looked.push(el); tell(el.getAttribute("data-pn"), el.getAttribute("data-round"), "seen"); }
  }
  function open(list, i) {
    if (win.open || !list.length) return;
    queue = list; looked = [];
    win.showModal();
    show(i || 0);
  }
  function lessBadge(n) {                                          // the numbers on the bells of this page
    document.querySelectorAll("[data-pn-count], #bell-badge").forEach(function (b) {
      var was = parseInt(b.textContent, 10) || 0;
      if (b.hidden || /\+/.test(b.textContent)) return;
      b.textContent = String(Math.max(was - n, 0));
      b.hidden = was - n <= 0;
    });
  }
  function close() {
    var done = looked.filter(fresh), kept = closedHere();
    done.forEach(function (el) {
      kept.push(mark(el));
      tell(el.getAttribute("data-pn"), el.getAttribute("data-round"), "close");
      document.querySelectorAll('.pn-row[data-news-open="' + el.getAttribute("data-pn") + '"]').forEach(function (r) { r.classList.remove("is-new"); });
    });
    try { sessionStorage.setItem(KEY, JSON.stringify(kept.slice(-200))); } catch (e) { /* a private window: the server remembers */ }
    if (marks && done.length) lessBadge(done.length);
    win.close();
  }
  function typed() {                                               // a form the person has begun (the browser brought it back, or already typing)
    return Array.prototype.some.call(document.querySelectorAll("form input, form textarea"), function (f) {
      if (f.type === "hidden" || f.disabled || !f.getClientRects().length) return false;
      return f.type === "checkbox" || f.type === "radio" ? false : f.value !== f.defaultValue;
    });
  }
  function busy() {
    var chat = document.getElementById("mg-chat");
    return document.querySelector("[data-tour-root], .modal-backdrop.is-open, .modal-backdrop:target, dialog[open], .flash--err, .drv-flash--err, [data-field-error]")
      || (chat && chat.getClientRects().length) || typed();
  }
  function auto() {
    if (win.getAttribute("data-auto") !== "1" || document.hidden || busy()) return;
    open(all.filter(fresh), 0);
  }

  win.querySelector("[data-pn-close]").addEventListener("click", close);
  win.addEventListener("cancel", function (e) { e.preventDefault(); close(); });          // Esc is the cross
  prev.addEventListener("click", function () { if (at > 0) show(at - 1); });
  next.addEventListener("click", function () { if (at < queue.length - 1) show(at + 1); });
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("[data-news-open]");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    var el = all.filter(function (x) { return x.getAttribute("data-pn") === a.getAttribute("data-news-open"); })[0];
    if (!el) return;                                               // it came after this page: the link opens /panel-news
    e.preventDefault();
    var bell = a.closest("details[data-pn-bell]");
    if (bell) bell.open = false;
    open([el], 0);
  });
  document.addEventListener("click", function (e) {               // the list of the bell closes by a press beside it
    document.querySelectorAll("details[data-pn-bell][open]").forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });
  document.querySelectorAll("[data-pn-shown]").forEach(function (s) { tell(s.getAttribute("data-pn-shown"), s.getAttribute("data-round"), "seen"); });
  if (document.hidden) document.addEventListener("visibilitychange", function once() { document.removeEventListener("visibilitychange", once); auto(); });
  else auto();
})();
