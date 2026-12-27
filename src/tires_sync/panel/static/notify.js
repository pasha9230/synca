// Уведомления менеджеру точки (решение владельца 2026-10-23: точки работают в панели, ВК — запасной). Пока открыта любая страница панели,
// раз в полминуты спрашивает /my-point/feed (заказы точки, записи «Для точки», строки её колокольчика — один источник с ним) и на новое
// даёт короткий звук и уведомление браузера. Разрешение на уведомления спрашивается только по кнопке «Включить уведомления» на «Рабочем месте»;
// звук браузер даёт каждой странице после нажатия на ней (кроме сайтов, которым он доверяет): пока звука нет, «Рабочее место» просит нажать;
// браузер без WebAudio не просит (нажатие звук не даст), а говорит, что звука не будет.
// Что уже показано, помнится отдельно для каждого входа (общий ПК точки). Без внешних сервисов: работает, пока страница открыта.
// «Рабочее место» (/my-point) на новое обновляется само (решение владельца 2026-11-10, вместо «Есть новое. Обновить»), но только когда точка
// ничего не делает: ~10 с без нажатий, клавиш и прокрутки, не открыто окно (подтверждение, «Передать клиента»), «ОТКАЗ» или меню, фокус не
// в поле ввода, нет уходящей формы. Занята — ждёт простоя. Не чаще раза в 30 с. Вкладка и поиск остаются (они в адресе), прокрутка — тоже.
(function () {
  "use strict";
  var KEY = "tires.notify.seen:", EVERY = 30000, MAX_SHOWN = 3, SEEN_MAX = 500, NOTHING = "новое видно только на странице и в колокольчике.";
  // Офис (решение владельца 2026-11-12): тот же звук по своим задачам «Позвонить…» заказов без чата, ключ меняется каждые 2 часа (/tasks/feed).
  var me = document.currentScript, FEED = (me && me.getAttribute("data-feed")) || "/my-point/feed";
  var button = document.querySelector("[data-notify-enable]"), state = document.querySelector("[data-notify-state]");
  var supported = "Notification" in window, audio = null, Ctx = window.AudioContext || window.webkitAudioContext;

  function showState() {
    if (!state) return;
    sayState();
    var more = state.closest && state.closest("[data-notify-switch]"), press = more && more.querySelector("summary");
    if (!press) return;                                   // the words are inside «Уведомления»: a mark on the button says to look
    if (!supported || Notification.permission === "denied" || !Ctx || muted()) press.setAttribute("data-note", ""); else press.removeAttribute("data-note");   // something is off, not «включены»
    press.title = state.textContent;
  }
  function sayState() {
    if (!supported) {
      state.textContent = Ctx ? "Этот браузер не показывает уведомления: будет только звук." : "Этот браузер не показывает уведомления и не даёт звук: " + NOTHING;
      return;
    }
    if (Notification.permission === "granted") { state.textContent = "Уведомления включены."; }
    else if (Notification.permission === "denied") { state.textContent = "Уведомления запрещены в настройках браузера: будет только звук."; }
    else { state.textContent = ""; }
    if (button) button.hidden = Notification.permission !== "default";
    if (!Ctx) {                                           // no WebAudio: a press gives no sound, so it is not asked for
      state.textContent = Notification.permission === "denied" ? "Уведомления запрещены в настройках браузера, а звук этот браузер не даёт: " + NOTHING
        : (state.textContent ? state.textContent + " " : "") + "Этот браузер не даёт звук: будут только уведомления.";
      return;
    }
    if (!muted()) return;
    state.textContent = (state.textContent ? state.textContent + " " : "") + "Нажмите на страницу, чтобы включить звук.";
  }
  function muted() { return !audio || audio.state !== "running"; }

  function unlock() {                                     // the browser lets a page sound only after a press on it
    try {
      if (Ctx) audio = audio || new Ctx();
      if (audio && audio.state === "suspended") { var on = audio.resume(); if (on && on.then) on.then(function () { showState(); if (!muted()) soundIsOn(); }, function () {}); }
    } catch (e) { if (!audio) Ctx = null; }               // WebAudio that cannot be made is none: no endless «Нажмите…»
    showState();
    if (!muted()) soundIsOn();
  }
  ["click", "keydown", "touchstart"].forEach(function (name) { document.addEventListener(name, unlock, {passive: true}); });

  function ring() {
    if (audio && audio.state === "suspended") {           // paused by the browser after it was allowed (Safari, a background tab)
      try { var on = audio.resume(); if (on && on.then) on.then(function () { if (!muted()) play(); }, function () {}); } catch (e) { /* muted */ }
      return;
    }
    if (!muted()) play();
  }

  function play() {
    try {
      [[880, 0], [660, 0.18]].forEach(function (tone) {
        var osc = audio.createOscillator(), gain = audio.createGain(), at = audio.currentTime + tone[1];
        osc.frequency.value = tone[0];
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.exponentialRampToValueAtTime(0.25, at + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.16);
        osc.connect(gain); gain.connect(audio.destination);
        osc.start(at); osc.stop(at + 0.17);
      });
    } catch (e) { /* no sound: the notification and the bell remain */ }
  }

  function tell(item) {
    if (!supported || Notification.permission !== "granted") return;
    try {
      var n = new Notification(item.title, {body: item.text || "", tag: item.key, icon: "/static/favicon.svg"});
      n.onclick = function () { window.focus(); if (item.href) window.location.href = item.href; n.close(); };
    } catch (e) { /* some browsers allow notifications only from a service worker: the sound and the bell remain */ }
  }

  function readSeen(who) {
    try { var raw = window.localStorage.getItem(KEY + who); return raw === null ? null : JSON.parse(raw); } catch (e) { return undefined; }
  }
  function writeSeen(who, keys) {
    try { window.localStorage.setItem(KEY + who, JSON.stringify(keys)); } catch (e) { /* private window: this page remembers it itself */ }
  }

  // The question «Клиент забрал?» comes twice: as itself (question-<order>-<stay>) and as its row of the bell (alert-question-<order>-<stay>-0):
  // one key, so one sound and one notification. Its stay is in the key: the order back at the point is asked anew and rings again.
  // «Сегодня возврат!» the same: itself (return-day-<date>-<hour>) and its row of the bell; the hour (09, 12, 15) makes it ring three times.
  function keyOf(key) { var m = /^alert-((?:question|return-day)-\d+-\d*)-\d+$/.exec(String(key)); return m ? m[1] : String(key); }
  function once(items) {
    var had = {};
    return items.filter(function (it) { var k = keyOf(it.key); if (had[k]) return false; had[k] = true; it.key = k; return true; });
  }

  function remember(seen, keys) {                         // the keys seen before and now, the newest last, at most SEEN_MAX
    var now = {}, out = [];
    keys.forEach(function (k) { now[k] = true; });
    (Array.isArray(seen) ? seen : []).forEach(function (k) { if (!now[k]) out.push(k); });
    out = out.concat(keys);
    return out.length > SEEN_MAX ? out.slice(out.length - SEEN_MAX) : out;
  }

  // --- one ring for all the tabs (2026-12-24): the keys are remembered before the ring, so a tab that looks later sees them as known;
  // two tabs that looked at the same moment — the one that marked the ring first in the browser's storage sounds, the other keeps quiet.
  var RANG = "tires.notify.rang";
  function otherTabRang(keys) {                           // true: every one of these keys was rung by another tab in the last minute
    try {
      var now = Date.now(), rang = JSON.parse(window.localStorage.getItem(RANG) || "{}") || {}, fresh = {}, mine = false;
      Object.keys(rang).forEach(function (k) { if (now - rang[k] < 60000) fresh[k] = rang[k]; });
      keys.forEach(function (k) { if (!fresh[k]) { mine = true; fresh[k] = now; } });
      window.localStorage.setItem(RANG, JSON.stringify(fresh));
      return !mine;
    } catch (e) { return false; }                         // no storage: this tab rings
  }

  // --- the office's hot counters (nav_hot): the clients handed over, the questions of the points, B2B, the messages — on their items of the
  // menu, on the titles of their sections (seen when a section is folded) and as «(N)» before the tab's title -----------------------------
  var TITLE = String(document.title || "").replace(/^\(\d+\) /, "");
  function badge(holder, key, n, cls, before) {
    var mark = holder.querySelector("[data-hot='" + key + "']");
    if (!n) { if (mark) mark.hidden = true; return; }
    if (!mark) {
      mark = document.createElement("span");
      mark.setAttribute("data-hot", key);
      mark.className = cls;
      holder.insertBefore(mark, before || null);
    }
    mark.textContent = n;
    mark.hidden = false;
  }
  function lightHot(data) {
    var total = 0;
    Object.keys(data.hot).forEach(function (key) { total += Number(data.hot[key]) || 0; });
    document.querySelectorAll("[data-hot-link]").forEach(function (holder) {   // nav_hot.LIVE_HOT; the others keep their marks till the next page
      var key = holder.getAttribute("data-hot-link");
      if (key in data.hot) badge(holder, key, Number(data.hot[key]) || 0, "sb-count sb-count--red");
    });
    Object.keys(data.hot_sec || {}).forEach(function (sec) {
      var fold = document.querySelector(".sb-group[data-sec='" + sec + "'] .sb-fold");
      if (fold) badge(fold, "sec-" + sec, Number(data.hot_sec[sec]) || 0, "sb-count sb-count--red sb-sec-count", fold.querySelector(".sb-sec-wait") || fold.querySelector(".sb-chev"));
    });
    var live = data.live || {};                           // nav_hot.live: the chats without an answer, the tasks — the item and its section alike
    document.querySelectorAll("[data-live-link]").forEach(function (holder) {
      var key = holder.getAttribute("data-live-link"), now = live[key];
      if (!now) return;
      badge(holder, "live-" + key, now.n, "sb-count", holder.querySelector(".sb-count"));
      var mark = holder.querySelector("[data-hot='live-" + key + "']");
      if (mark) mark.classList.toggle("sb-count--red", now.red);
    });
    var sales = live.chats && document.querySelector(".sb-group[data-sec='sales'] .sb-fold");
    if (sales) badge(sales, "wait-sales", live.chats.n, "sb-count sb-sec-count sb-sec-wait", sales.querySelector(".sb-chev"));
    document.title = (total ? "(" + total + ") " : "") + TITLE;
    soundHint(data.sound !== false && (Number(data.hot.handovers) || 0) + (Number(data.hot.b2b_referrals) || 0) > 0);   // only what rings
  }

  // «Включить звук» (2026-12-24; moved off the content 2026-12-26): the browser lets a page sound only after a press on it — any press on the
  // page lets the sound. While the sound is wanted and the page is mute: a quiet mark on the bell, and once a session of the tab the hint —
  // in the free place of the top bar (a wide screen) or in the list of the bell (a phone, a tablet); nothing of the page moves or is covered.
  // «×»: not today (this browser). The sound was on in this tab: the hint is not shown on its next pages, only the mark while they are mute.
  var hint = null, HINT_OFF = "tires.sound.hint.off", SOUND_ON = "tires.sound.on";
  function today() { var d = new Date(); return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(); }
  function hintOff() {
    try { return window.localStorage.getItem(HINT_OFF) === today(); } catch (e) { return false; }
  }
  function bellMark(mute) {
    var bell = document.getElementById && document.getElementById("bell-btn");
    if (!bell || !bell.classList || mute === bell.classList.contains("is-mute")) return;
    if (mute) bell.classList.add("is-mute"); else bell.classList.remove("is-mute");
    bell.title = mute ? "Звук уведомлений выключен браузером: нажмите в любом месте страницы" : "";
  }
  function soundIsOn() {                                  // the page sounds now: the mark goes, the next pages of the tab do not ask
    session(SOUND_ON, "1");
    bellMark(false);
    if (!hint) return;
    if (hint.className.indexOf("snd-hint--row") < 0) { hint.hidden = true; return; }
    hint.firstChild.textContent = "Звук включён";         // in the open list: the press on the bell let the sound, nothing jumps under the finger
    hint.firstChild.disabled = true;
  }
  function soundHint(want) {
    if (!want || !Ctx || !muted() || !document.getElementById) {
      if (hint && !muted()) soundIsOn(); else if (hint) hint.hidden = true;
      bellMark(false);                                    // nothing waits any more: no sound is missed, the bell is as usual
      return;
    }
    var pop = document.getElementById("bell-pop"), bar = document.querySelector(".topbar");
    bellMark(true);
    if (hintOff() || session(SOUND_ON)) { if (hint) hint.hidden = true; return; }
    if (hint) { hint.hidden = false; return; }
    var wide = window.matchMedia && window.matchMedia("(min-width:1200px)").matches, place = wide ? bar : pop;
    if (!place) return;
    var on = document.createElement("button"), off = document.createElement("button");
    hint = document.createElement("div");
    hint.className = "snd-hint" + (wide ? "" : " snd-hint--row");
    hint.setAttribute("data-sound-hint", "");
    on.type = off.type = "button";
    on.className = "snd-hint-on";
    on.textContent = "Включить звук";
    on.title = "Браузер даёт звук только после нажатия на страницу. Выключить звук совсем: «Настройки (общие) → Уведомления → Мои уведомления»";
    on.addEventListener("click", unlock);
    off.className = "snd-hint-off";
    off.textContent = "×";
    off.title = "Не напоминать сегодня";
    off.setAttribute("aria-label", "Не напоминать о звуке сегодня");
    off.addEventListener("click", function () {
      try { window.localStorage.setItem(HINT_OFF, today()); } catch (e) { /* private window: this page only */ }
      hint.hidden = true;
    });
    hint.appendChild(on); hint.appendChild(off);
    if (wide) place.appendChild(hint); else place.insertBefore(hint, document.getElementById("bell-list"));
  }

  var memory = null;                                      // what this page has seen when the browser keeps nothing
  function check() {
    if (window.tiresSignedOut) { clearInterval(timer); return; }              // the sign-in is over: no more looks until the page is loaded again
    // «seen=1»: the tab is in front — only then may the feed count a showing of «Заказ должен был приехать» (arrival_remind, 2026-11-27)
    var url = FEED + (FEED === "/my-point/feed" && document.visibilityState === "visible" ? "?seen=1" : "");
    fetch(url, {credentials: "same-origin", headers: {"Accept": "application/json"}}).then(function (r) {
      if (r.redirected) { window.tiresSignedOut = true; clearInterval(timer); }                      // an expired login answers with the login page
      if (!r.ok || r.redirected) throw new Error(r.status);
      return r.json();
    }).then(function (data) {
      changed(data.rev);
      if (data.hot) lightHot(data);                       // the office: the menu's red «new» counters and the tab's title (2026-12-24)
      if (typeof data.team === "number") {                // «Сообщения» (№82): the counter of the menu, fresh on every look
        document.querySelectorAll("[data-team-count]").forEach(function (m) { m.textContent = data.team; m.hidden = !data.team; });
      }
      var items = once(data.items || []), keys = items.map(function (it) { return it.key; });
      var who = String(data.who || ""), stored = readSeen(who), seen = stored === undefined ? memory : stored;
      // What was shown is added to, never replaced (2026-11-27): two tabs of one login with other feeds (the office tab and one «Работать
      // как точка», a tab in front and one behind) wrote their own lists over each other, and each saw the other's items as new on every
      // look — the endless sound and notifications. A key once seen stays seen (the newest SEEN_MAX kept); what is to ring again gets a new key.
      memory = remember(seen, keys);
      writeSeen(who, memory);
      var quiet = !!(data.notify && data.notify.on === false);              // the office or the point switched them off (point_notify)
      if (data.notify && data.notify.ask > 0) offerSoon();
      if (!seen) return;                                  // the first look: what is there now is not new
      var known = {};
      seen.forEach(function (k) { known[k] = true; });
      var added = items.filter(function (it) { return !known[it.key]; });
      if (!added.length) return;
      refreshSoon();
      if (quiet) return;                                  // no sound, no notification: the page and the bell still show it
      added = added.filter(function (it) { return !it.quiet; });              // an item the server keeps quiet (office_notify, a stage for the office)
      if (!added.length) return;
      if (otherTabRang(added.map(function (it) { return it.key; }))) return;                         // two tabs of one login: one sound and one notification (the first tab)
      ring();
      added.slice(0, MAX_SHOWN).forEach(tell);
      if (added.length > MAX_SHOWN) tell({key: "more", title: "Ещё " + (added.length - MAX_SHOWN), text: FEED === "/my-point/feed" ? "Новое на «Рабочем месте»" : "Новые задачи и сообщения", href: FEED === "/my-point/feed" ? "/my-point" : "/tasks"});
    }).catch(function () { /* no connection: the bell shows it; the next look tries again */ });
  }

  // --- «Рабочее место» обновляется само, пока точка ничего не делает --------------------------------------------------------------------
  var PAGE = !!(window.location && window.location.pathname === "/my-point"), IDLE = 10000, WAIT = 2000;
  var SCROLL = "tires.mypoint.scroll", LAST = "tires.mypoint.reloaded";
  var active = Date.now(), sending = false, waiting = null, reloaded = 0;
  var BUSY = ".modal-backdrop.is-open, dialog[open], [aria-modal='true'].is-open, details.mp-refuse[open], details.mp-handover[open], " +
             "details.pt-menu[open], details.mp-more[open], details.notify-switch[open], #bell-pop:not([hidden]), [aria-busy='true']";

  function session(name, value) {
    try {
      if (value === undefined) return window.sessionStorage.getItem(name);
      if (value === null) window.sessionStorage.removeItem(name); else window.sessionStorage.setItem(name, value);
    } catch (e) { /* private window: no memory between the loads */ }
    return null;
  }
  function typing() {
    var el = document.activeElement;
    if (!el || !el.matches) return false;
    return el.matches("textarea, select, [contenteditable=''], [contenteditable='true'], input:not([type=button]):not([type=submit]):not([type=reset]):not([type=hidden])");
  }
  function edited() {                                     // a field typed in and left (the search, «Другой»): a reload would wipe the text
    try {
      if (typeof document.querySelectorAll !== "function") return false;     // no such API: nothing to keep
      var fields = document.querySelectorAll("input:not([type=hidden]), textarea") || [];
      for (var i = 0; i < fields.length; i++) {
        var f = fields[i];
        if (!f) continue;
        var box = f.type === "checkbox" || f.type === "radio";
        if (box ? ("defaultChecked" in f && f.checked !== f.defaultChecked) : ("defaultValue" in f && f.value !== f.defaultValue)) return true;
      }
    } catch (e) { /* an odd field: never blocks the refresh for good */ }
    return false;
  }
  function idle() {                                       // the point does nothing: no press, key or scroll lately, no window, no field, no form going
    if (Date.now() - active < IDLE || sending || typing() || edited()) return false;
    return !document.querySelector(BUSY);
  }
  function soon() {                                       // not more often than once in 30 s, this load and the one before
    var last = Math.max(reloaded, Number(session(LAST)) || 0);
    return Date.now() - last < EVERY;
  }
  function auto(on) {                                     // the reload is the page's own, not a press: it does not prolong the sign-in (common.person_acts)
    try { document.cookie = "tires_auto=" + (on ? "1; max-age=15" : "; max-age=0") + "; path=/my-point; SameSite=Lax"; } catch (e) { /* no cookies */ }
  }
  function reload() {
    auto(true);
    reloaded = Date.now();
    session(LAST, String(reloaded));
    var url = String(window.location.href).split("#")[0];
    session(SCROLL, JSON.stringify({url: url, y: window.scrollY || window.pageYOffset || 0}));   // one scroll (2026-11-28): the window, as app.js pageBox
    window.location.replace(url);                         // a GET of the same address (the tab, the search): never a form sent again
  }
  function tryRefresh() {
    waiting = null;
    if (idle() && !soon()) { reload(); return; }
    waiting = setTimeout(tryRefresh, WAIT);               // busy: look again a little later, until the point is idle
  }
  function refreshSoon() {
    if (PAGE && !waiting) tryRefresh();
  }
  function moved() { active = Date.now(); }
  // Офис поменял состав, клиента, даты, комментарий заказа точки (решение владельца 2026-11-25): отпечаток ленты не тот, что у страницы, —
  // страница обновляется тихо (без звука и уведомления), по тем же правилам простоя.
  function changed(rev) {
    var holder = PAGE && document.querySelector("[data-point-rev]");
    if (holder && rev && holder.getAttribute("data-point-rev") !== String(rev)) refreshSoon();
  }

  if (PAGE) {
    auto(false);
    ["click", "keydown", "touchstart", "pointerdown", "wheel", "input", "scroll"].forEach(function (name) {
      document.addEventListener(name, moved, {passive: true, capture: true});
    });
    window.addEventListener("scroll", moved, {passive: true});
    window.addEventListener("submit", function (e) { if (!e.defaultPrevented) sending = true; });     // asked by a window: not yet sent
    window.addEventListener("pageshow", function (e) { if (e.persisted) { sending = false; moved(); } });
    try {                                                 // back where the point was before the refresh
      var was = JSON.parse(session(SCROLL) || "null");
      session(SCROLL, null);
      if (was && was.url === String(window.location.href).split("#")[0] && was.y > 0) {
        var put = function () { window.scrollTo(0, was.y); active = 0; };   // a place kept by the old panel (.main) goes on the window too
        if (document.readyState === "complete") put(); else window.addEventListener("load", put);
      }
    } catch (e) { /* nothing kept */ }
  }

  // --- «Разрешите уведомления» (the owner 2026-11-25): until the browser is answered, at most 3 times a day (the server counts them,
  // point_notify.ask), never while one types or a window is open; «Разрешить» asks the browser by the press itself ----------------------
  var CSRF = (me && me.getAttribute("data-csrf")) || "", offered = false, offerWait = null;
  function send(url, fields) {
    var body = new FormData();
    body.append("csrf", CSRF);
    Object.keys(fields || {}).forEach(function (k) { body.append(k, fields[k]); });
    return fetch(url, {method: "POST", credentials: "same-origin", body: body, headers: {"Accept": "application/json"}})
      .then(function (r) { if (!r.ok || r.redirected) throw new Error(r.status); return r.json(); });
  }
  function answered() {
    showState();
    if (supported && Notification.permission !== "default" && CSRF) send("/my-point/notify/answer", {permission: Notification.permission}).catch(function () {});
  }
  function askBrowser() {
    unlock();
    var asked = Notification.requestPermission(answered);
    if (asked && asked.then) asked.then(answered);
  }
  function calm() { return !typing() && !document.querySelector(BUSY); }
  function offerSoon() {
    if (offered || offerWait || FEED !== "/my-point/feed" || !supported || Notification.permission !== "default" || !CSRF) return;
    if (!document.createElement || !document.body) return;
    offerWait = setTimeout(function () { offerWait = null; offer(); }, 3000);
  }
  function offer() {
    if (offered || Notification.permission !== "default") return;
    if (!calm()) { offerWait = setTimeout(function () { offerWait = null; offer(); }, 5000); return; }     // typing: later, quietly
    offered = true;                                       // one ask per page load at most; the server says if one is due at all
    send("/my-point/notify/ask", {}).then(function (got) {
      if (!got || !got.ok) return;
      var box = document.createElement("div");
      box.className = "notify-ask";
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-label", "Разрешите уведомления");
      box.setAttribute("data-notify-ask", "");
      var text = document.createElement("p");
      text.textContent = "Разрешите уведомления, чтобы не пропустить заказы, возвраты и задачи офиса.";
      var yes = document.createElement("button"), no = document.createElement("button");
      yes.type = no.type = "button";
      yes.className = "btn btn--primary btn--sm";
      yes.textContent = "Разрешить";
      no.className = "btn btn--secondary btn--sm";
      no.textContent = "Позже";
      yes.addEventListener("click", function () { box.remove(); askBrowser(); });
      no.addEventListener("click", function () { box.remove(); });
      box.appendChild(text); box.appendChild(yes); box.appendChild(no);
      document.body.appendChild(box);
    }).catch(function () { /* no connection: the next page asks */ });
  }

  if (button && supported) {
    button.addEventListener("click", askBrowser);
  }
  unlock();                                               // a site the browser trusts may sound at once; otherwise after a press
  var timer = setInterval(check, EVERY);
  check();
})();
