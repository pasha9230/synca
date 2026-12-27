// Tires Sync: минимальное поведение без фреймворков.
(function () {
  "use strict";
  // Крестик из набора иконок (_ui.html, icon("x", "i-sm")): кнопки «закрыть / убрать», которые строит скрипт
  var X_ICON = '<svg class="i i-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  // Вход завершён, пока страница была открыта: сервер отвечает переходом на /login. Тогда так и сказать, а не «проверьте соединение»
  var SIGNED_OUT = "Вход завершён: обновите страницу и войдите снова.";
  function signedIn(r) {
    if (r.redirected && /\/login(\?|$)/.test(r.url || "")) { var gone = new Error("signed out"); gone.signedOut = window.tiresSignedOut = true; throw gone; }
    return r;
  }
  function whyNot(err, text) { return err && err.signedOut ? SIGNED_OUT : text; }
  var pageToast = null;                                               // the toast of 10) for the other blocks (13d)

  // 1) Фильтры применяются сразу при выборе
  document.addEventListener("change", function (e) {
    var form = e.target.closest && e.target.closest("form[data-autosubmit]");
    if (form && !e.target.closest("[data-no-autosubmit]")) form.submit();
  });

  // 1а) «Ширина», «Профиль», «Диаметр» (_catalog_filters.html): несколько значений из списка; выдача обновляется, когда список закрыт
  // после изменения, по Enter на значении или кнопкой «Показать», но не на каждую отметку и не по Tab. Esc закрывает список.
  function mselChanged(box) {
    return Array.prototype.some.call(box.querySelectorAll("input[type=checkbox]"), function (i) { return i.checked !== i.defaultChecked; });
  }
  document.querySelectorAll("details.msel-box").forEach(function (box) {
    box.addEventListener("toggle", function () {
      var form = box.closest("form");
      if (!box.open && form && mselChanged(box)) form.submit();
    });
    box.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && box.open) { e.preventDefault(); e.stopPropagation(); box.open = false; box.querySelector("summary").focus(); }
      else if (e.key === "Enter" && e.target.type === "checkbox" && box.closest("form")) { e.preventDefault(); box.closest("form").submit(); }
    });
  });
  document.addEventListener("click", function (e) {                  // a click outside closes an open list (and asks the page if it changed)
    document.querySelectorAll("details.msel-box[open]").forEach(function (box) { if (!box.contains(e.target)) box.open = false; });
  });

  // 2) Выбор позиций: «выбрать все» в таблице бренда и нижняя панель массовых действий
  function syncSelection() {
    var rows = document.querySelectorAll("[data-select-row]");
    var checked = 0;
    rows.forEach(function (box) {
      if (box.checked) checked += 1;
      var tr = box.closest("tr");
      if (tr) tr.classList.toggle("is-selected", box.checked);
    });
    document.querySelectorAll("[data-select-all]").forEach(function (all) {
      var table = all.closest("table");
      if (!table) return;
      var boxes = table.querySelectorAll("[data-select-row]");
      var n = Array.prototype.filter.call(boxes, function (b) { return b.checked; }).length;
      all.checked = n > 0 && n === boxes.length;
      all.indeterminate = n > 0 && n < boxes.length;
    });
    var bar = document.getElementById("bulk");
    if (bar) {
      bar.hidden = checked === 0;
      var counter = bar.querySelector("[data-count]");
      if (counter) counter.textContent = checked;
    }
  }
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (t.matches && t.matches("[data-select-all]")) {
      var table = t.closest("table");
      if (table) table.querySelectorAll("[data-select-row]").forEach(function (b) { b.checked = t.checked; });
      syncSelection();
    } else if (t.matches && t.matches("[data-select-row]")) {
      syncSelection();
    }
  });
  var clearBtn = document.getElementById("bulk-clear");
  if (clearBtn) clearBtn.addEventListener("click", function () {
    document.querySelectorAll("[data-select-row], [data-select-all]").forEach(function (b) { b.checked = false; });
    syncSelection();
  });
  syncSelection();

  // 3) Кнопка доступна только после галочки «Я понимаю»
  document.querySelectorAll("[data-requires]").forEach(function (btn) {
    var ids = btn.dataset.requires.split(",").map(function (s) { return document.getElementById(s.trim()); });
    var sync = function () { btn.disabled = !ids.every(function (c) { return c && c.checked; }); };
    ids.forEach(function (c) { if (c) c.addEventListener("change", sync); });
    btn.addEventListener("resync", sync);
    sync();
  });

  // 4) После отправки формы кнопки блокируются, на нажатой появляется «Применяю…»
  document.addEventListener("submit", function (e) {
    var buttons = e.target.querySelectorAll("button[data-busy]");
    if (!buttons.length) return;
    var clicked = e.submitter;
    setTimeout(function () {
      buttons.forEach(function (b) {
        b.disabled = true;
        if (b === clicked) { b.classList.add("is-busy"); b.textContent = b.dataset.busy; }
      });
    }, 0);
  });

  // Форма с data-once снова свободна (часть 6)
  var freeOnce = function (form) {
    clearTimeout(form.onceWatch); form.onceWatch = null;
    delete form.dataset.sent;
    form.querySelectorAll("button[aria-busy]").forEach(function (b) { b.removeAttribute("aria-busy"); });
  };

  // После «Назад» браузер возвращает страницу из кеша с заблокированными кнопками
  window.addEventListener("pageshow", function (e) {
    // a form with the key of the server (form_once), sent before «Назад», works again: a repeat writes nothing. Without the key it stays blocked
    document.querySelectorAll("form[data-once]").forEach(function (form) {
      if (form.dataset.sent && form.querySelector('input[name="once_key"]')) freeOnce(form);
    });
    if (!e.persisted) return;
    var card = document.querySelector("form[data-owin]");                // the card of an order from the cache of «Назад»: read it again, so that
    if (card && !card.querySelector("[data-item-new]")) {                // the positions are fresh (З6); the answer to a POST (…/save with an error)
      var posted = String(location.pathname || "").match(/^\/orders\/(\d+)\/./);    // is opened by its address, never sent again
      if (posted && typeof location.replace === "function") location.replace("/orders/" + posted[1]);
      else if (typeof location.reload === "function") location.reload();
    }
    document.querySelectorAll("button.is-busy").forEach(function (b) { b.classList.remove("is-busy"); });
    document.querySelectorAll("button[data-busy]").forEach(function (b) { b.disabled = false; });
    document.querySelectorAll("[data-requires]").forEach(function (b) { b.dispatchEvent(new Event("resync")); });
    document.querySelectorAll("form[data-owin]").forEach(function (form) {    // the card of an order, sent before «Назад» (data-once): it works again
      if (!form.dataset.sent || form.querySelector("[data-item-new]")) return;  // «Новый заказ» stays blocked: one more press would be one more order
      delete form.dataset.sent;
      form.querySelectorAll("button").forEach(function (b) { b.removeAttribute("aria-busy"); });
      form.querySelectorAll("[data-find-code], [data-find-text], [data-find-price], [data-find-auto]").forEach(function (f) { f.value = ""; });   // the row went with it: not twice
    });
  });

  // 5) Закрытие сообщений
  document.addEventListener("click", function (e) {
    var c = e.target.closest && e.target.closest(".flash .close");
    if (c) c.closest(".flash").remove();
  });

  // 6) Окно предпросмотра объявления
  function closeModals() {
    document.querySelectorAll(".modal-backdrop.is-open").forEach(function (m) { m.classList.remove("is-open"); });
  }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeModals(); });
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (t.classList && t.classList.contains("modal-backdrop")) { closeModals(); return; }
    if (t.closest && t.closest("[data-close-modal]")) { closeModals(); return; }
    var rb = t.closest && t.closest("[data-rollback]");
    if (rb) {
      ["rb1", "rb2"].forEach(function (id) { var c = document.getElementById(id); if (c) { c.checked = false; c.dispatchEvent(new Event("change")); } });
      document.getElementById("rb-form").action = "/history/rollback/" + rb.getAttribute("data-rollback");
      document.getElementById("rb-version").textContent = rb.getAttribute("data-rollback");
      document.getElementById("rollback").classList.add("is-open");
      return;
    }
    var opener = t.closest && t.closest("[data-preview]");
    if (!opener) return;
    var body = document.getElementById("pvbody");
    var box = document.getElementById("pv");
    if (!body || !box) return;
    body.innerHTML = '<div class="loading"><span class="spinner"></span>Загружаю…</div>';
    box.classList.add("is-open");
    fetch("/catalog/preview/" + encodeURIComponent(opener.getAttribute("data-preview")), {credentials: "same-origin"})
      .then(function (r) { if (!r.ok || r.redirected) throw new Error("load"); return r.text(); })
      .then(function (html) { body.innerHTML = html; })
      .catch(function () { body.innerHTML = '<p class="muted" style="padding:24px">Не удалось загрузить предпросмотр.</p>'; });
  });

  // 10) Действия на месте: страница не перезагружается, результат виден сразу
  (function () {
    var box = document.getElementById("toasts");
    function toast(text, kind, link) {
      if (!box) return;
      var t = document.createElement("div");
      t.className = "toast toast--" + (kind || "ok");
      var span = document.createElement("span");
      span.textContent = text;
      t.appendChild(span);
      if (link) {
        var a = document.createElement("a");
        a.href = link; a.textContent = "Посмотреть и применить";
        t.appendChild(a);
      }
      var x = document.createElement("button");
      x.type = "button"; x.className = "toast-x"; x.setAttribute("aria-label", "Закрыть"); x.innerHTML = X_ICON;
      x.addEventListener("click", function () { t.remove(); });
      t.appendChild(x);
      box.appendChild(t);
      setTimeout(function () { t.remove(); }, kind === "err" ? 12000 : 7000);
    }
    pageToast = toast;                                                // 13d: the answer of a press, seen where the page stays
    function setPending(n) {
      document.querySelectorAll("[data-pend-count]").forEach(function (el) {
        el.textContent = n;
        if (el.id === "navpend" || el.hasAttribute("data-pend-hide")) el.hidden = !n;    // the menu and the bottom bar of a phone
      });
      document.querySelectorAll("[data-pend-title]").forEach(function (el) { el.textContent = "Неподтверждённых изменений: " + n; });
      document.querySelectorAll("[data-pend-ask]").forEach(function (el) { el.setAttribute("data-confirm", "Правок: " + n + ". " + el.getAttribute("data-pend-ask")); });
      var bar = document.getElementById("pendbar");
      if (bar) bar.hidden = !n;
      var apply = document.querySelector("[data-pending-apply]");
      if (apply && !n) apply.disabled = true;                         // nothing to apply: the draft of the form is gone
      if (n && window.tiresPending) window.tiresPending();             // the bar of the settings pages: the line and the draft anew
    }
    function swap(old, url) {
      return fetch(url, {credentials: "same-origin"}).then(function (r) {
        if (!r.ok || r.redirected) throw new Error("load");
        return r.text();
      }).then(function (html) {
        old.innerHTML = html.trim();
        syncSelection();
        document.dispatchEvent(new Event("tires:table-loaded"));
      });
    }
    function targets() {
      var items = document.getElementById("items");
      return items ? [items] : [];
    }
    document.addEventListener("submit", function (e) {
      var form = e.target;
      if (!form.hasAttribute || !form.hasAttribute("data-ajax")) return;
      if (e.submitter && e.submitter.hasAttribute("formaction")) return;   // a button that goes to its own page (not an in-place action)
      e.preventDefault();
      var submitter = e.submitter;
      var data = new FormData(form);
      if (submitter && submitter.name) data.append(submitter.name, submitter.value);
      var affected = targets();
      var wasBulk = form.dataset.scope === "bulk";
      fetch(form.action, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { if (!signedIn(r).ok) throw new Error("http " + r.status); return r.json(); })
        .then(function (res) {
          if (res.staged !== undefined) setPending(res.staged);
          toast(res.message, res.ok ? "ok" : "err", res.ok && res.staged ? res.review_url : "");
          if (!res.ok) return;
          if (wasBulk) {
            document.querySelectorAll("[data-select-row], [data-select-all]").forEach(function (b) { b.checked = false; });
            syncSelection();
          }
          return Promise.all(affected.map(function (el) {
            return swap(el, el.dataset.url);
          })).catch(function () { toast("Изменение сохранено, но строку не удалось обновить: обновите страницу.", "err"); });
        })
        .catch(function (err) { toast(whyNot(err, "Не удалось выполнить действие: проверьте соединение и повторите."), "err"); });
    });
  })();

  // 7) Кнопка «Скопировать»: берёт значение поля, на которое указывает data-copy
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-copy]");
    if (!btn) return;
    var field = document.querySelector(btn.getAttribute("data-copy"));
    if (!field) return;
    if (!btn.dataset.label) btn.dataset.label = btn.textContent;
    var done = function () {
      btn.textContent = "Скопировано";
      clearTimeout(btn._t);
      btn._t = setTimeout(function () { btn.textContent = btn.dataset.label; }, 2000);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(field.value).then(done, function () { field.select(); });
    } else {
      field.select();
    }
  });

  // 8) Сворачивание бокового меню (состояние запоминается)
  (function () {
    var app = document.querySelector(".app");
    var logo = app && app.querySelector(".sb-logo");
    if (!logo) return;
    app.querySelectorAll(".sb-link").forEach(function (a) { if (!a.title) a.title = a.textContent.replace(/\d+/g, "").trim(); });
    var btn = document.createElement("button");
    btn.type = "button"; btn.className = "sb-toggle";
    btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16M15 10l-2 2 2 2"/></svg>';
    logo.appendChild(btn);
    var store = function (key, value) { try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (err) { return null; } };
    var set = function (c) {
      app.classList.toggle("is-collapsed", c);
      btn.title = c ? "Развернуть меню" : "Свернуть меню";
      btn.setAttribute("aria-label", btn.title);
      btn.setAttribute("aria-expanded", String(!c));
    };
    set(store("ts-sb-collapsed") === "1");
    btn.addEventListener("click", function () {
      var c = !app.classList.contains("is-collapsed");
      set(c); store("ts-sb-collapsed", c ? "1" : "0");
    });
  })();

  // 8a) Меню телефона («бургер» в верхней полосе, office-mobile.css): выезжает слева, закрывается фоном, Esc и переходом
  (function () {
    //    «Ещё» нижней панели телефона (шаг 8, 2026-12-23) открывает то же меню
    var app = document.querySelector(".app"), btns = document.querySelectorAll("[data-mnav]"), btn = btns[0];
    if (!app || !btn || !document.body.classList.contains("ofc")) return;
    var shade = document.createElement("div");
    shade.className = "mnav-shade"; shade.setAttribute("aria-hidden", "true"); app.appendChild(shade);
    var set = function (open) {
      app.classList.toggle("is-nav-open", open);
      btns.forEach(function (b) { b.setAttribute("aria-expanded", String(open)); });
      document.documentElement.classList.toggle("is-nav-lock", open);
    };
    btns.forEach(function (b) { b.addEventListener("click", function () { btn = b; set(!app.classList.contains("is-nav-open")); }); });
    shade.addEventListener("click", function () { set(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && app.classList.contains("is-nav-open")) { set(false); btn.focus(); } });   // focus back on the one that opened it
    app.querySelectorAll(".sidebar a.sb-link").forEach(function (a) { a.addEventListener("click", function () { set(false); }); });
  })();

  // 8b) Таблицы на телефоне карточками (office-mobile.css, table.m-cards): каждой ячейке — название её колонки из шапки
  //     (data-mlabel, учитывая colspan). Только на узком экране офиса; таблицы, пришедшие позже (каталог), — по MutationObserver.
  //     Таблица с data-m-scroll остаётся таблицей и прокручивается в своём блоке.
  (function () {
    //     Точка (body.pt-ui, point-mobile.css, 2026-11-28): только таблицы с data-m-cards.
    var office = document.body.classList.contains("ofc"), point = document.body.classList.contains("pt-ui");
    if (!(office || point) || !window.matchMedia) return;
    var narrow = window.matchMedia("(max-width:760px)"), pick = office ? ".page table.table" : ".page table.table[data-m-cards]";
    var label = function (table) {
      if (table.hasAttribute("data-m-scroll") || table.closest("[data-m-scroll]")) return;
      var head = table.tHead && table.tHead.rows[table.tHead.rows.length - 1], names = [];
      if (head) Array.prototype.forEach.call(head.cells, function (th) {
        var text = th.querySelector("input,select,button") ? "" : th.textContent.replace(/\s+/g, " ").trim();
        for (var k = 0; k < (th.colSpan || 1); k++) names.push(text);
      });
      var bodies = Array.prototype.slice.call(table.tBodies); if (table.tFoot) bodies.push(table.tFoot);
      bodies.forEach(function (body) {
        Array.prototype.forEach.call(body.rows, function (tr) {
          var at = 0;
          Array.prototype.forEach.call(tr.cells, function (td) {
            var span = td.colSpan || 1;
            if (span === 1 && !td.hasAttribute("data-mlabel")) td.setAttribute("data-mlabel", names[at] || "");
            if (span > 1) td.classList.add("m-span");
            at += span;
          });
        });
      });
      table.classList.add("m-cards");
    };
    var run = function () { if (narrow.matches) document.querySelectorAll(pick).forEach(label); };
    var timer = 0;
    new MutationObserver(function () { clearTimeout(timer); timer = setTimeout(run, 60); }).observe(document.body, { childList: true, subtree: true });
    if (narrow.addEventListener) narrow.addEventListener("change", run);
    run();
  })();

  // 9) Всплывающая расшифровка: [data-tip-title] + [data-tip]
  (function () {
    var pop = document.createElement("div");
    pop.className = "tip-pop"; pop.setAttribute("role", "tooltip"); document.body.appendChild(pop);
    var show = function (el) {
      pop.innerHTML = "";
      var b = document.createElement("b"); b.textContent = el.dataset.tipTitle || "";
      pop.append(b, el.dataset.tip || "");
      var r = el.getBoundingClientRect(), w = pop.offsetWidth, ph = pop.offsetHeight;
      var x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), innerWidth - w - 8), y = r.top - ph - 8;
      if (y < 8) y = r.bottom + 8;
      pop.style.left = x + "px"; pop.style.top = y + "px"; pop.classList.add("is-on");
    };
    var hide = function () { pop.classList.remove("is-on"); };
    var find = function (e) { return e.target.closest && e.target.closest("[data-tip]"); };
    document.addEventListener("mouseover", function (e) { var el = find(e); if (el) show(el); else hide(); });
    document.addEventListener("focusin", function (e) { var el = find(e); if (el) show(el); });
    // телефон (2026-11-28): тап по «?» открывает подсказку, тап мимо — закрывает (на телефоне нет наведения, iOS не даёт фокус)
    document.addEventListener("click", function (e) { var el = find(e); if (el) show(el); else hide(); });
    document.addEventListener("focusout", hide);
    document.addEventListener("scroll", hide, true);
  })();
  // 5) Список брендов исключений: поиск и счётчик отмеченных
  (function () {
    document.addEventListener("input", function (e) {
      var box = e.target;
      if (!box.matches || !box.matches("[data-brand-filter]")) return;
      var table = document.getElementById(box.getAttribute("data-brand-filter"));
      var q = box.value.trim().toLowerCase();
      if (table) table.querySelectorAll("tbody tr[data-name]").forEach(function (tr) { tr.hidden = q !== "" && tr.getAttribute("data-name").indexOf(q) === -1; });
    });
    // свой % клиента (_client_brands.html): у поля-сдвига рядом % клиента по каждому нашему, пересчёт при вводе; проверку делает сервер
    document.addEventListener("input", function (e) {
      var box = e.target;
      if (!box.matches || !box.matches("[data-shift-field]")) return;
      var raw = box.value.trim().replace(",", ".").replace("\u2212", "-").replace(/\s/g, "");
      var shift = raw === "" ? 0 : Number(raw);
      document.querySelectorAll("[data-total-of]").forEach(function (cell) {
        if (cell.getAttribute("data-total-of") !== box.name) return;
        if (!isFinite(shift)) { cell.textContent = "—"; cell.classList.remove("text-err"); return; }
        var total = Math.round((Number(cell.getAttribute("data-our")) + shift) * 100) / 100;
        cell.textContent = total + " %";
        cell.classList.toggle("text-err", total < -50 || total > 300);
      });
    });
    document.addEventListener("change", function (e) {
      var box = e.target;
      if (!box.matches || !box.matches("input[name=excluded]")) return;
      var table = box.closest("table");
      var out = table && document.querySelector("[data-brand-count=" + table.id + "]");
      if (out) out.textContent = table.querySelectorAll("input[name=excluded]:checked").length;
    });
  })();
  // 5a) Ошибка формы под полем: сервер называет поле (flash с категорией «field:<имя>»), сообщение переезжает под это поле, поле подсвечено
  //     и в фокусе. Поля нет на странице — сообщение остаётся вверху, как было.
  document.querySelectorAll("[data-field-error]").forEach(function (note) {
    var parts = note.getAttribute("data-field-error").split("@"), name = parts[0], scope = parts[1], field = null;
    // «имя@N»: the field of the form whose hidden «id» is N (a page of several forms, as the points); «имя@new»: the form without an id
    var forms = scope ? Array.prototype.filter.call(document.querySelectorAll("form"), function (f) {
      var id = f.querySelector("input[name=id]");
      return scope === "new" ? !(id && id.value) : !!(id && id.value === scope);
    }) : [document];
    forms.forEach(function (root) {
      root.querySelectorAll("[name]").forEach(function (el) { if (!field && el.name === name && el.type !== "hidden") field = el; });
    });
    if (!field) return;
    var folded = field.closest("details");                   // a field in a folded block («Дополнительно»): open it, or the message would be lost
    if (folded) folded.open = true;
    var hint = document.createElement("p"), id = "err-" + name;
    hint.className = "hint hint--err"; hint.id = id; hint.setAttribute("role", "alert");
    hint.textContent = note.querySelector(".flash-text") ? note.querySelector(".flash-text").textContent : note.textContent;
    field.classList.add("is-err"); field.setAttribute("aria-invalid", "true"); field.setAttribute("aria-describedby", id);
    var box = field.closest(".field");                        // inside the field's own block: a grid of fields keeps its cells
    if (box) box.appendChild(hint); else field.parentNode.insertBefore(hint, field.nextSibling);
    note.remove();
    field.addEventListener("input", function () { field.classList.remove("is-err"); field.removeAttribute("aria-invalid"); }, {once: true});
    if (field.scrollIntoView) field.scrollIntoView({block: "center"});
    field.focus();
  });
  // 5b) Форма с data-confirm спрашивает подтверждение окном панели (не системным окном браузера): заголовок (data-confirm-title), что
  //     произойдёт (data-confirm), кнопка действия (data-confirm-ok; data-confirm-danger — красная). «Отмена», Esc, щелчок мимо — ничего не уходит.
  //     Слушатель на перехвате: срабатывает раньше data-once, иначе кнопка погасла бы и после отказа; после «Да» форма уходит обычным путём.
  var askWin = null;
  //     The pressed button may carry the question itself (a form of many actions: only this one asks).
  function asks(form, submitter) { return submitter && submitter.hasAttribute("data-confirm") ? submitter : form; }
  //     A browser without requestSubmit (iOS before 16): form.submit() forgets the button — its address and its name=value are put on the form.
  function sendAs(form, submitter) {
    if (submitter && submitter.hasAttribute("formaction")) form.action = submitter.formAction;
    if (submitter && submitter.name) {
      var sent = document.createElement("input");
      sent.type = "hidden"; sent.name = submitter.name; sent.value = submitter.value;
      form.appendChild(sent);
    }
    form.submit();
  }
  function askConfirm(form, submitter) {
    var by = asks(form, submitter);
    if (!askWin) {
      askWin = document.createElement("div");
      askWin.className = "modal-backdrop confirm-window"; askWin.id = "confirm-window";
      askWin.setAttribute("role", "dialog"); askWin.setAttribute("aria-modal", "true"); askWin.setAttribute("aria-labelledby", "confirm-window-h");
      askWin.innerHTML = '<div class="modal confirm-modal"><div class="modal-head"><h2 id="confirm-window-h"></h2></div>' +
        '<div class="modal-body"><p class="confirm-text"></p></div><div class="modal-foot"><button type="button" class="btn btn--secondary" data-confirm-cancel>Отмена</button>' +
        '<button type="button" class="btn" data-confirm-go></button></div></div>';
      document.body.appendChild(askWin);
    }
    var go = askWin.querySelector("[data-confirm-go]"), cancel = askWin.querySelector("[data-confirm-cancel]"), danger = by.hasAttribute("data-confirm-danger");
    var back = submitter || form.querySelector("button");
    cancel.onclick = function () { askWin.classList.remove("is-open"); if (back) back.focus(); };   // this window only, the focus back where it was
    askWin.querySelector("h2").textContent = by.getAttribute("data-confirm-title") || "Подтвердите действие";
    askWin.querySelector(".confirm-text").textContent = by.getAttribute("data-confirm");
    askWin.querySelector(".confirm-text").classList.toggle("confirm-text--lines", by.hasAttribute("data-confirm-lines"));   // a line each (a hand-out)
    go.textContent = by.getAttribute("data-confirm-ok") || "Да, выполнить";
    go.className = "btn " + (danger ? "btn--danger" : "btn--primary");
    go.onclick = function () {
      askWin.classList.remove("is-open");
      form.dataset.confirmed = "1";
      var field = form.querySelector("input[data-confirm-field]");          // the server takes the press as confirmed (else it asks on a page)
      if (field) field.value = "yes";
      if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined); else sendAs(form, submitter);
      setTimeout(function () { delete form.dataset.confirmed; }, 0);       // a send stopped on the way (a check of the browser) asks again next time
    };
    askWin.classList.add("is-open");
    (danger ? cancel : go).focus();                                         // what cannot be undone: the keyboard starts on «Отмена»
  }
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || (asks(form, e.submitter) === form && !form.matches("form[data-confirm]"))) return;
    if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }       // the press after «Да»: goes on to data-once and the server
    e.preventDefault(); e.stopPropagation();
    askConfirm(form, e.submitter);
  }, true);

  // 5e) «Заказ поставщику» (_order_supplier.html): строки сверки появляются по очереди — «проверяется…», затем ✓ / ! / ✗ (итог посчитан
  //     сервером, без JS он виден сразу; при «меньше движения» — тоже сразу). «Подтвердить» показывает «Оформляем…» до ответа страницы.
  document.querySelectorAll("[data-supplier-check]").forEach(function (list) {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var lines = list.querySelectorAll(".supplier-line"), actions = document.querySelector("[data-supplier-actions]");
    lines.forEach(function (li) { li.classList.add("is-checking"); });
    if (actions) actions.classList.add("is-checking");
    lines.forEach(function (li, n) {
      setTimeout(function () {
        li.classList.remove("is-checking");
        if (n === lines.length - 1 && actions) actions.classList.remove("is-checking");
      }, 250 * (n + 1));
    });
  });
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("form[data-supplier-go]") || form.dataset.sent) return;
    var busy = form.parentNode.querySelector("[data-supplier-busy]");
    if (busy) { busy.hidden = false; form.hidden = true; }
  });

  // 6) Форма с data-once отправляется один раз: кнопка гаснет после нажатия
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("form[data-once]")) return;
    if (form.dataset.sent) { e.preventDefault(); return; }
    form.dataset.sent = "1";
    form.querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-busy", "true"); });
    if (!form.querySelector('input[name="once_key"]')) return;           // without the key of the server a second send could write twice: stays blocked
    form.onceWatch = setTimeout(function () {                            // still here: the connection broke or the panel does not answer
      freeOnce(form);
      if (pageToast) pageToast("Панель долго не отвечает: запись могла пройти. Нажмите ещё раз, НЕ меняя данных, — дважды не запишется.", "err");
    }, 20000);
  });

  // 7) Фото в чат: браузер уменьшает снимок до 1600 px (JPEG) до отправки, иначе фото с телефона не пройдёт по размеру запроса (1 МБ).
  //    Форма ответа одна: текст уходит вместе с фото тем же запросом (сервер шлёт сначала фото, потом текст); без фото форма уходит как обычно.
  //    Если браузер фото не открыл (например, HEIC не в Safari), небольшой файл уходит как есть, большой не отправляется.
  //    Само уменьшение — photo-shrink.js (общее с чеками водителя и ДДС).
  var photoShrink = (window.tiresPhoto && window.tiresPhoto.shrink) || function () { return Promise.reject(new Error("photo-shrink.js not loaded")); };   // the file did not load: a small photo goes as it is
  var PHOTO_RAW_MAX = (window.tiresPhoto && window.tiresPhoto.rawMax) || 900 * 1024;
  var photoNote = function (form, text) {
    var note = form.querySelector("[data-photo-note]");
    if (note) { note.textContent = text; note.classList.add("text-err"); }
    clearTimeout(form.sendWatch); form.sendWatch = null;                 // the send is over: the watch of part 7d must not overwrite this note
    delete form.dataset.sent;
    form.querySelectorAll("button").forEach(function (b) { b.removeAttribute("aria-busy"); });
  };
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (e.defaultPrevented || !form.matches || !form.matches("form[data-photo-form]") || !window.fetch || !window.FormData) return;     // a second press (part 6 stopped it)
    var input = form.querySelector("input[type=file]");
    var file = input && input.files && input.files[0];
    if (!file) return;
    e.preventDefault();
    var send = function (blob, name) {
      var data = new FormData(form);
      data.set("photo", blob, name);
      // The answer is a redirect to the chat: it is not followed here, or that hidden page would take the message about the send
      // (also «не отправляйте повторно») and the manager would see a page without it.
      return fetch(form.action, { method: "POST", body: data, credentials: "same-origin", redirect: "manual" }).then(function (r) {
        if (r.status === 413) { photoNote(form, "Файл слишком большой для отправки: выберите другое фото."); return; }
        if (r.type !== "opaqueredirect") { photoNote(form, "Панель не приняла фото (код " + r.status + "): обновите страницу."); return; }
        var query = new URLSearchParams();
        ["f", "acc"].forEach(function (k) { var v = form.elements[k] && form.elements[k].value; if (v) query.set(k, v); });
        var qs = query.toString();
        if (form.dataset.back) { window.location.href = form.dataset.back; return; }   // the order window it was sent from (its column «Чат Авито»)
        window.location.href = form.action.replace(/\/send(-image)?$/, "") + (qs ? "?" + qs : "");       // the chat page shows the result (or asks to log in)
      });
    };
    photoShrink(file).then(function (blob) { return send(blob, "photo.jpg"); }, function () {
      if (file.size > PHOTO_RAW_MAX) { photoNote(form, "Браузер не смог открыть это фото (например, HEIC). Сохраните его как JPEG или отправьте из Safari."); return; }
      return send(file, file.name || "photo");
    }).catch(function () { photoNote(form, "Нет связи с панелью: фото не отправлено, попробуйте ещё раз."); });
  });

  // 7b) Фото в чат: после выбора видно имя файла (уйдёт по кнопке «Отправить» вместе с текстом), «×» убирает выбранное фото, текст не трогает
  var photoChosen = function (form, file) {
    var note = form.querySelector("[data-photo-note]"), clear = form.querySelector("[data-photo-clear]");
    if (note) {
      if (note.dataset.idle === undefined) note.dataset.idle = note.textContent;
      note.textContent = file ? "Фото: " + file.name + " (уйдёт первым, до текста)." : note.dataset.idle;
      note.classList.remove("text-err");
    }
    if (clear) clear.hidden = !file;
  };
  document.addEventListener("change", function (e) {
    var input = e.target, form = input.closest && input.closest("form[data-photo-form]");
    if (!form || input.type !== "file") return;
    photoChosen(form, input.files && input.files[0]);
  });
  document.addEventListener("click", function (e) {
    var button = e.target.closest && e.target.closest("[data-photo-clear]"), form = button && button.closest("form[data-photo-form]");
    if (!form || form.dataset.sent) return;                              // a send has begun: the photo is already on its way, «×» would only hide it
    var input = form.querySelector("input[type=file]");
    if (input) input.value = "";
    photoChosen(form, null);
    if (input) input.focus();                                            // «×» hides itself: the keyboard stays on the photo button
  });

  // 7d) Ответ в чат: «Отправить» не зависает. После «Назад» браузер возвращает страницу из кеша с формой «уже отправлена» (часть 6),
  //     и кнопка молча не нажималась; если панель не ответила за 45 с — тоже. Кнопка снова доступна, подсказка просит проверить чат.
  //     Повторное нажатие безопасно: метка отправки та же, сервер не отправит сообщение второй раз.
  var CHAT_SEND_WAIT = 45000;
  var chatSendAgain = function (form, text) {
    clearTimeout(form.sendWatch); form.sendWatch = null;
    delete form.dataset.sent;
    form.querySelectorAll("button").forEach(function (b) { b.removeAttribute("aria-busy"); b.disabled = false; });
    var note = form.querySelector("[data-photo-note]");
    if (note) { note.textContent = text; note.classList.add("text-err"); }
  };
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("form[data-photo-form]") || !form.dataset.sent || form.sendWatch) return;    // a blocked second press keeps the first watch
    form.sendWatch = setTimeout(function () {
      if (form.dataset.sent) chatSendAgain(form, "Панель долго не отвечает: обновите страницу и проверьте чат, прежде чем отправлять ещё раз.");
    }, CHAT_SEND_WAIT);
  });
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    document.querySelectorAll("form[data-photo-form]").forEach(function (form) {
      if (form.dataset.sent) chatSendAgain(form, "Страница открыта из истории браузера: обновите её, чтобы увидеть, ушло ли сообщение.");
    });
  });

  // 7c) Меню «Ещё» (details.menu): закрывается щелчком мимо и клавишей Esc
  document.addEventListener("click", function (e) {
    document.querySelectorAll("details.menu[open]").forEach(function (m) { if (!m.contains(e.target)) m.removeAttribute("open"); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") document.querySelectorAll("details.menu[open]").forEach(function (m) { m.removeAttribute("open"); });
  });

  // 8) Каталог: скрыть цену поставщика на экране (например, при показе клиенту). Только вид, данные не меняются.
  var SP_KEY = "tires.hideSupplierPrice";
  var spStore = function (value) {
    try { if (value === undefined) return localStorage.getItem(SP_KEY); localStorage.setItem(SP_KEY, value); } catch (err) { return null; }
  };
  var spApply = function () {
    var hidden = spStore() === "1";
    document.body.classList.toggle("hide-sp", hidden);
    document.querySelectorAll("[data-toggle-sp]").forEach(function (b) {
      b.setAttribute("aria-pressed", hidden ? "true" : "false");
      var label = b.querySelector("[data-sp-label]");
      if (label) label.textContent = hidden ? "Показать цену поставщика" : "Скрыть цену поставщика";
    });
  };
  document.addEventListener("click", function (e) {
    if (!e.target.closest || !e.target.closest("[data-toggle-sp]")) return;
    spStore(spStore() === "1" ? "0" : "1");
    spApply();
  });
  spApply();
  document.addEventListener("tires:table-loaded", spApply);
  // 9) Заказы: перетаскивание карточек между колонками доски
  (function () {
    var board = document.getElementById("board");
    if (board && document.body.classList.contains("o2-orders")) {
      var mobileBoard = window.matchMedia("(max-width: 760px)");
      var boardColumns = Array.from(board.querySelectorAll(".col"));
      boardColumns.forEach(function (col) {
        var head = col.querySelector(".col-head");
        if (!head) return;
        col.dataset.desktopFolded = col.classList.contains("is-folded") ? "1" : "0";
        head.dataset.desktopToggle = head.hasAttribute("data-fold-toggle") ? "1" : "0";
        if (head.tagName !== "BUTTON") {
          head.addEventListener("keydown", function (event) {
            if (mobileBoard.matches && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); head.click(); }
          });
        }
      });
      var setBoardLayout = function () {
        boardColumns.forEach(function (col) {
          var head = col.querySelector(".col-head");
          if (!head) return;
          var folded = mobileBoard.matches || col.dataset.desktopFolded === "1";
          col.classList.toggle("is-folded", folded);
          if (mobileBoard.matches || head.dataset.desktopToggle === "1") {
            head.setAttribute("data-fold-toggle", "");
            head.setAttribute("aria-expanded", folded ? "false" : "true");
          } else {
            head.removeAttribute("data-fold-toggle");
            head.removeAttribute("aria-expanded");
          }
          if (head.tagName !== "BUTTON") {
            if (mobileBoard.matches) { head.setAttribute("role", "button"); head.setAttribute("tabindex", "0"); }
            else { head.removeAttribute("role"); head.removeAttribute("tabindex"); }
          }
        });
      };
      setBoardLayout();
      mobileBoard.addEventListener("change", setBoardLayout);
    }
    if (!board) return;
    var dragged = null, LEFT = "tires.board-left", keepLeft = false, was = null;
    // the board scrolls sideways: after a card is moved (the page loads again) it stays on the same columns (2026-11-28), not back to the first
    try { was = JSON.parse(sessionStorage.getItem(LEFT) || "null"); sessionStorage.removeItem(LEFT); } catch (e) { was = null; }
    var navBoard = window.performance && performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
    if (was && was.path === window.location.pathname && was.left > 0 && (was.keep || (navBoard && navBoard.type === "reload"))) {
      var putLeft = function () { board.scrollLeft = was.left; };
      putLeft();
      window.addEventListener("load", putLeft);
    }
    window.addEventListener("pagehide", function () {
      try { sessionStorage.setItem(LEFT, JSON.stringify({path: window.location.pathname, left: board.scrollLeft, keep: keepLeft})); } catch (e) { /* private mode: from the first column */ }
    });
    var say = function (text) {
      var box = document.getElementById("board-msg");
      if (!box) return;
      box.querySelector(".flash-text").textContent = text;
      box.hidden = false;
    };
    // a closed stage is folded into a narrow column: its head unfolds it and folds it back
    board.addEventListener("click", function (e) {
      var head = e.target.closest && e.target.closest("[data-fold-toggle]");
      if (!head) return;
      var col = head.closest(".col"), open = col.classList.toggle("is-folded") === false;
      head.setAttribute("aria-expanded", open ? "true" : "false");
    });
    board.addEventListener("dragstart", function (e) {
      var card = e.target.closest && e.target.closest('.ocard[draggable="true"]');     // false: no right to move orders
      if (!card) return;
      dragged = card; card.classList.add("is-drag");
      e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", card.dataset.card);
    });
    board.addEventListener("dragend", function () {
      if (dragged) dragged.classList.remove("is-drag");
      dragged = null;
      board.querySelectorAll(".col.is-over").forEach(function (c) { c.classList.remove("is-over"); });
    });
    board.addEventListener("dragover", function (e) {
      var col = e.target.closest && e.target.closest(".col");
      if (!col || !dragged) return;
      e.preventDefault();
      board.querySelectorAll(".col.is-over").forEach(function (c) { if (c !== col) c.classList.remove("is-over"); });
      col.classList.add("is-over");
    });
    board.addEventListener("drop", function (e) {
      var col = e.target.closest && e.target.closest(".col");
      if (!col || !dragged) return;
      e.preventDefault();
      var card = dragged;
      if (card.closest(".col") === col) return;
      keepLeft = true;                                                     // a move: the board comes back on the same columns
      var data = new FormData();
      data.append("csrf", board.dataset.csrf); data.append("stage_id", col.dataset.stage);
      fetch("/orders/" + card.dataset.card + "/move", {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { return signedIn(r).json(); })
        .then(function (res) {
          if (!res.ok && res.go) { window.location.href = res.go; return; }     // «Шины остаются на точке?»: the card asks (2026-10-29)
          if (!res.ok) { say(res.message); return; }
          if (res.send && window.tiresSendWindow) { window.tiresSendWindow(res.send, board.dataset.csrf); return; }   // the board reloads when it closes
          window.location.reload();
        })
        .catch(function (err) { say(whyNot(err, "Не удалось перенести заказ: проверьте соединение.")); });
    });
  })();
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-copy]");
    if (!btn) return;
    var el = document.getElementById(btn.dataset.copy);
    if (!el) return;
    el.select();
    if (navigator.clipboard) { navigator.clipboard.writeText(el.value).then(function () { btn.textContent = "Скопировано"; }); }
    else { document.execCommand("copy"); btn.textContent = "Скопировано"; }
  });
  document.querySelectorAll("form.rule-form").forEach(function (form) {
    var trigger = form.querySelector("[name=trigger]"), action = form.querySelector("[name=action]");
    var labels = {remind: "Текст напоминания", tag_add: "Тег (одно слово или фраза)", tag_remove: "Тег (одно слово или фраза)"};
    function sync() {
      form.querySelectorAll("[data-trigger]").forEach(function (el) { el.hidden = el.dataset.trigger !== trigger.value; });
      form.querySelectorAll("[data-action]").forEach(function (el) { el.hidden = el.dataset.action.split(" ").indexOf(action.value) < 0; });
      var label = form.querySelector("[data-text-label]");
      if (label && labels[action.value]) { label.textContent = labels[action.value]; }
    }
    trigger.addEventListener("change", sync); action.addEventListener("change", sync); sync();
  });
  // «Чаты»: the thread has no scroll of its own (owner's word 2026-11-09: only the page scrolls), so the page opens at the last message
  (function () {                                    // the owner 13.11: on a wide screen the chat box takes the screen below its top, its messages scroll
    var box = document.querySelector("[data-chat-box]");
    if (!box || !window.matchMedia) return;
    var wide = window.matchMedia("(min-width: 1101px)");
    function fit() {
      if (!wide.matches) { box.style.height = ""; return; }
      var top = Math.max(16, box.getBoundingClientRect().top);
      box.style.height = Math.max(360, window.innerHeight - top - 16) + "px";
    }
    fit();
    window.addEventListener("resize", fit);
    document.addEventListener("scroll", fit, {capture: true, passive: true});
  })();
  function chatScroller(el) {                         // the box that scrolls the thread: the thread itself on a wide screen ([data-chat-box]), else the document (one scroll, 2026-11-28)
    for (var n = el; n; n = n.parentElement) {
      var y = getComputedStyle(n).overflowY;
      if ((y === "auto" || y === "scroll") && n.scrollHeight > n.clientHeight) return n;
    }
    return document.scrollingElement || document.documentElement;
  }
  function chatBottom(box) {                          // where the screen ends for the thread: above a reply field stuck to the bottom
    var comp = document.querySelector(".chat-composer"), view = box === document.scrollingElement || box === document.documentElement ? window.innerHeight : box.getBoundingClientRect().bottom;
    if (comp && !(box.classList && box.classList.contains("chat-thread")) && getComputedStyle(comp).position === "sticky") view -= comp.getBoundingClientRect().height;   // the thread scrolls by itself: the field is below it
    return view;
  }
  function chatAtEnd(thread) {
    var last = thread.lastElementChild;
    return !last || last.getBoundingClientRect().bottom <= chatBottom(chatScroller(thread)) + 40;
  }
  function chatToEnd() {
    var thread = document.querySelector(".chat-thread"), last = thread && thread.lastElementChild;
    if (!last) return;
    var box = chatScroller(thread), comp = document.querySelector(".chat-composer");
    var end = box !== thread && comp && getComputedStyle(comp).position !== "sticky" ? comp : last;   // the old view: the reply field under the thread in sight too
    var over = end.getBoundingClientRect().bottom - chatBottom(box);
    if (over > 0) box.scrollTop += over + 8;
  }
  var chatListHeld = false;                         // the list put its place back in the box the chat scrolls too: the chat's end stays where it is (below)
  (function () {                                    // «Чаты»: the list keeps its place (owner's word 2026-10-24: a chat picked low in the list, a reload, and the list was at the top again)
    var list = document.querySelector(".chats-list"), live = document.getElementById("chats-live");
    if (!list || !live) return;
    var KEY = "chats-list-place", place = live.dataset.place || "";    // the list as the server reads it: state, account, search (not the address as typed)
    function active() { return list.querySelector(".chat-row.is-active"); }
    // ТЗ №87: the list of «Новый вид» (and the old one on a middle screen) has no scroll of its own, it moves with the page;
    // its place is the place of that box. A narrow screen with the list and the chat one under the other in that box: the chat's last message wins (as before).
    var visible = !!list.getClientRects().length, box = visible ? chatScroller(list) : list, thread = document.querySelector(".chat-thread");
    var lr = list.getBoundingClientRect(), tr = thread && thread.getClientRects().length ? thread.getBoundingClientRect() : null;
    var shared = box !== list && !!tr && chatScroller(thread) === box && lr.left < tr.right && tr.left < lr.right;
    function reveal() {                              // the open chat's row in sight, moving the box of the list (the list, or the page beside the chat); a stacked chat: nothing moves
      var row = active();
      if (!row || shared) return;
      var page = box === document.scrollingElement || box === document.documentElement;
      var top = page ? 0 : box.getBoundingClientRect().top, bottom = page ? window.innerHeight : box.getBoundingClientRect().bottom, at = row.getBoundingClientRect();
      if (at.top < top || at.bottom > bottom) box.scrollTop += at.top - top - Math.max(0, (bottom - top - row.offsetHeight) / 2);
    }
    function places() {
      try { var all = JSON.parse(sessionStorage.getItem(KEY) || "{}"); return all && typeof all === "object" ? all : {}; } catch (e) { return {}; }
    }
    var mark = places()[place];                     // a click on a chat, a form of the chat, F5: the page is loaded again, the list comes back where it was
    if (typeof mark === "number" && visible && !shared) {
      box.scrollTop = mark;
      chatListHeld = box !== list && !!thread && chatScroller(thread) === box;   // side by side in one box: no jump to the chat's end, now or when photos load
    }
    if (visible) reveal();
    window.addEventListener("pagehide", function () {    // each list (state, account, search) keeps its own place in this tab
      if (!visible || shared || !list.getClientRects().length) return;      // hidden beside the order panel or a phone's open chat: the place it had stays
      var all = places();
      if (!(place in all) && Object.keys(all).length >= 20) all = {};
      all[place] = box.scrollTop;
      try { sessionStorage.setItem(KEY, JSON.stringify(all)); } catch (e) { /* private mode: the list starts at the top */ }
    });
    function after(bar) {                            // what follows the filter row: the rows of the chats or the empty note
      var nodes = [];
      for (var n = bar ? bar.nextSibling : null; n; n = n.nextSibling) nodes.push(n);
      return nodes;
    }
    document.addEventListener("click", function (e) {    // «Обновить список»: the rows are drawn again in place, the open chat stays where it is on the screen
      var link = e.target.closest && e.target.closest("[data-chats-relist]");
      if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      var row = active(), offset = row ? row.getBoundingClientRect().top - list.getBoundingClientRect().top : null, top = list.scrollTop;   // the list's own scroll; a box above it keeps its place by itself
      fetch(window.location.href, {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { if (!r.ok || r.redirected) throw new Error("page"); return r.text(); })
        .then(function (html) {
          var fresh = new DOMParser().parseFromString(html, "text/html").querySelector(".chats-list");
          var bar = list.querySelector(".chats-filter"), freshBar = fresh && fresh.querySelector(".chats-filter");
          if (!bar || !freshBar) throw new Error("page");
          after(bar).forEach(function (n) { list.removeChild(n); });     // the search typed and an open filter menu stay as they are
          after(freshBar).forEach(function (n) { list.appendChild(document.adoptNode(n)); });
          var count = bar.querySelector(".ml-auto"), freshCount = freshBar.querySelector(".ml-auto");
          if (count && freshCount) count.innerHTML = freshCount.innerHTML;
          list.scrollTop = top;
          var now = active();
          if (now && offset !== null) list.scrollTop += now.getBoundingClientRect().top - list.getBoundingClientRect().top - offset;
          var note = document.getElementById("chats-order");
          if (note) note.hidden = true;
          var off = document.getElementById("chats-offline");   // the list is fresh again: no «Нет связи» left from an earlier miss
          if (off) { off.hidden = true; delete off.dataset.stale; }
        })
        .catch(function () {                         // the page never reloads itself: «Нет связи» says what to do
          var bar = document.getElementById("chats-offline");
          if (bar) { bar.hidden = false; bar.dataset.stale = "1"; }   // the list is old: the next good poll reads the page before it hides the bar
        });
    });
  })();
  // «Чаты» with no anchor: the page (or the chat's own box) at the last message. The order card (ТЗ №87, instead of the owner's 2026-11-09):
  // its chat column never scrolls the page on opening, F5, «Сохранить» or a new stage, only back from a send there (#order-chat, its
  // scroll-margin in panel.css sets the place). A list whose place came back in the box the chat scrolls too (a middle screen, side by side): the list wins.
  var chatThread = document.querySelector(".chat-thread"), orderChat = document.querySelector(".order-chat");
  var inOrder = !!(orderChat && chatThread && orderChat.contains(chatThread));
  if (chatThread && !chatListHeld && ((!window.location.hash && !inOrder) || window.location.hash === "#order-chat")) {
    chatToEnd();
    var chatMoved = false;                          // photos load after the first scroll and push the end down: follow them until the person scrolls
    ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (type) { window.addEventListener(type, function () { chatMoved = true; }, {once: true, passive: true}); });
    document.querySelectorAll(".chat-thread img").forEach(function (img) {
      if (!img.complete) img.addEventListener("load", function () { if (!chatMoved) chatToEnd(); });
    });
  }
  (function () {                                    // «Чаты»: the order column folds away and comes back; the choice is remembered on this computer
    var layout = document.querySelector(".chats-layout");
    if (!layout) return;
    var folded = false;
    try { folded = !!localStorage.getItem("chats-deal-folded"); } catch (e) { folded = false; }
    function show() {                                 // the buttons are found again each time: the live update below redraws them
      var fold = document.querySelector("[data-deal-fold]"), unfold = document.querySelector("[data-deal-unfold]");
      layout.classList.toggle("is-deal-folded", folded);
      if (fold) fold.setAttribute("aria-expanded", folded ? "false" : "true");
      if (unfold) unfold.hidden = !folded;
    }
    function set(value) {
      folded = value;
      try { localStorage.setItem("chats-deal-folded", folded ? "1" : ""); } catch (e) { /* private mode: only this page */ }
      show();
    }
    show();
    document.addEventListener("click", function (e) {
      var fold = e.target.closest && e.target.closest("[data-deal-fold]"), unfold = e.target.closest && e.target.closest("[data-deal-unfold]");
      if (fold) { set(true); var u = document.querySelector("[data-deal-unfold]"); if (u) u.focus(); }
      if (unfold) { set(false); var f = document.querySelector("[data-deal-fold]"); if (f) f.focus(); }
    });
    document.addEventListener("chats:refilled", show);
  })();
  (function () {                                    // «Чаты»: an open page asks for fresh messages and updates itself in place (no reload, no jumping)
    var box = document.getElementById("chats-live");
    if (!box) return;
    var sig = box.dataset.sig, busy = false, misses = 0;
    function offline(on) {                           // two misses in a row (a cut connection, an expired login): say so, the list is not live
      var bar = document.getElementById("chats-offline");
      if (!bar) return;
      bar.hidden = !on;
      if (!on) delete bar.dataset.stale;
    }
    function stale() { var bar = document.getElementById("chats-offline"); return !!(bar && bar.dataset.stale); }
    function hrefs(root) { return Array.prototype.map.call(root.querySelectorAll(".chats-list .chat-row"), function (a) { return a.getAttribute("href"); }); }
    function refill(doc) {
      // rows that are on the page get their text, time and dot refreshed where they are; the order of the list and its scroll stay as the person left them
      var rows = doc.querySelectorAll(".chats-list .chat-row");
      Array.prototype.forEach.call(rows, function (fresh) {
        var want = fresh.getAttribute("href"), mine = null;
        Array.prototype.forEach.call(document.querySelectorAll(".chats-list .chat-row"), function (row) { if (row.getAttribute("href") === want) mine = row; });
        if (mine) { mine.innerHTML = fresh.innerHTML; mine.className = fresh.className; }
      });
      var note = document.getElementById("chats-order");
      if (note) note.hidden = hrefs(document).join("|") === hrefs(doc).join("|");
      var thread = document.querySelector(".chat-thread"), fresh = doc.querySelector(".chat-thread");
      if (thread && fresh && thread.innerHTML !== fresh.innerHTML) {
        var atEnd = chatAtEnd(thread);              // the page scrolls, not the thread: a person at the last message sees the new one too
        thread.innerHTML = fresh.innerHTML;
        if (atEnd) chatToEnd();
      }
      var oth = document.querySelector("[data-chat-oth]"), freshOth = doc.querySelector("[data-chat-oth]");
      if (oth && freshOth) {
        var details = oth.querySelector("details"), freshDetails = freshOth.querySelector("details");
        if (details && freshDetails) freshDetails.open = details.open;
        if (oth.innerHTML !== freshOth.innerHTML) oth.replaceWith(freshOth);
      }
      var held = false;
      [".chats-main .card-head", ".o2-order-line", ".chats-deal"].forEach(function (sel) {      // the head and the deal block follow too, unless a hand is in them
        var mine = document.querySelector(sel), fresh = doc.querySelector(sel);
        if (!(mine && fresh && mine.innerHTML !== fresh.innerHTML && !mine.contains(document.activeElement))) return;
        if (mine.closest("[data-order-panel]") && mine.querySelector("details[open], .o2-toggle:checked")) { held = true; return; }   // the panel stands beside the chat: what is half typed in it waits while the reply is written
        var picker = mine.querySelector(".chat-pick");             // «Подобрать позицию» stays as it is (what is typed, its list of suggestions)
        mine.innerHTML = fresh.innerHTML;
        var slot = mine.querySelector(".chat-pick");
        if (picker && slot) {
          var order = slot.querySelector("[name=order_id]"), kept = picker.querySelector("[name=order_id]");
          if (order && kept) kept.value = order.value;                    // the order of the chat as it is now: the server checks it
          slot.parentNode.replaceChild(picker, slot);
        }
      });
      document.dispatchEvent(new Event("chats:refilled"));
      var live = doc.getElementById("chats-live");
      if (live && !held) sig = box.dataset.sig = live.dataset.sig;           // held: the next poll asks again, the panel catches up once nothing is half typed
    }
    function signedOut() {                           // no more questions to the server until the page is loaded again: the bar says to sign in
      window.clearInterval(timer);
      var bar = document.getElementById("chats-offline"), text = bar && bar.querySelector(".flash-text");
      if (text) text.textContent = SIGNED_OUT;
      offline(true);
    }
    function ask() {
      if (window.tiresSignedOut) { signedOut(); return; }
      if (busy || document.hidden) return;
      busy = true;
      var data = new FormData();
      data.append("csrf", box.dataset.csrf); data.append("chat", box.dataset.chat || "");
      fetch("/chats/refresh", {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { if (!signedIn(r).ok || r.redirected) throw new Error("refresh"); return r.json(); })
        .then(function (res) {                      // the bar hides only when the page is as fresh as the server: nothing new, or read and refilled
          if (!(res.sig && res.sig !== sig) && !stale()) { misses = 0; offline(false); return null; }
          return fetch(box.dataset.page || window.location.href, {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})   // the order window reads its chat's page
            .then(function (r) { if (!signedIn(r).ok || r.redirected) throw new Error("page"); return r.text(); })
            .then(function (html) {
              misses = 0;                            // the connection is there: a page it cannot read is no «Нет связи»
              try { refill(new DOMParser().parseFromString(html, "text/html")); }
              catch (err) { console.error("chats refill", err); return; }    // the bar (and its «stale») stays: the next poll tries again
              offline(false);
            });
        })
        .catch(function (err) {
          if (err && err.signedOut) { signedOut(); return; }
          misses += 1;
          if (misses >= 2) offline(true);
        })
        .then(function () { busy = false; });
    }
    var timer = window.setInterval(ask, 15000);
  })();
  document.addEventListener("click", function (e) {   // «В лист ожидания» in the head of a chat: the form «Клиент ждёт эту шину» opens where it stands (the owner 2026-11-09)
    var b = e.target.closest && e.target.closest("[data-chat-wait-open]"), box = document.getElementById("chat-wait");
    if (!b || !box || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    var unfold = document.querySelector("[data-deal-unfold]");
    if (unfold && !unfold.hidden) unfold.click();                // the old view: a folded order column comes back
    box.open = true;
    window.setTimeout(function () {                               // after the panel of the new view has opened and taken the focus
      box.scrollIntoView({block: "nearest"});
      var first = box.querySelector("input[name=brand]");
      if (first) first.focus();
    }, 0);
  });
  (function () {                                    // «Чаты» of the new view: the order in a panel on the right (the owner 2026-11-04); #order in the address, so «Назад» closes it
    var panel = document.querySelector("[data-order-panel]");
    if (!panel) return;
    var KEY = "chat-order-panel", MARK = "#order", WITHIN = 30000, pushed = false, chat = panel.getAttribute("data-chat");
    var viewport = document.querySelector("meta[name=viewport]"), wide = null, loading = true;
    function isOpen() { return panel.classList.contains("is-open"); }
    function phone(on) {                                                   // the page is laid out at width=1280: on a phone the open panel takes the real screen
      if (!viewport) return;
      if (on && window.screen.width < 768) { wide = viewport.content; viewport.content = "width=device-width, initial-scale=1"; }
      else if (!on && wide) { viewport.content = wide; wide = null; }
    }
    function flashes() {                                                   // on a phone the panel covers the page: what the panel's form answered is read in the panel
      var note = document.querySelector(".page .msgs");
      if (wide && note && note.children.length) panel.insertBefore(note, panel.querySelector(".chats-deal"));
    }
    function show(on) {
      if (on === isOpen()) return;
      var wasIn = panel.contains(document.activeElement);
      phone(on);
      panel.classList.toggle("is-open", on);
      document.body.classList.toggle("o2-panel-open", on);
      if (on && !loading) panel.querySelector("[data-order-panel-close]").focus();    // a page back after a form leaves the focus to the person (the reply)
      if (!on) { var read = panel.querySelector(".msgs"); if (read) read.parentNode.removeChild(read); }
      if (!on && wasIn) { var opener = document.querySelector("[data-order-panel-open]"); if (opener) opener.focus(); }
    }
    function open() {
      if (window.location.hash !== MARK) { history.pushState(history.state, "", MARK); pushed = true; }
      show(true);
    }
    function close() {
      if (window.location.hash === MARK) {
        if (pushed) { pushed = false; history.back(); return; }             // the step «open» goes away: popstate below folds the panel
        history.replaceState(history.state, "", window.location.pathname + window.location.search);
      }
      show(false);
    }
    function sync() { show(window.location.hash === MARK); }
    function remember() {                                                  // a form of the panel comes back as a new page: the panel opens once more, on this chat only
      try { sessionStorage.setItem(KEY, chat + ":" + Date.now()); } catch (e) { /* private mode: the panel stays closed */ }
    }
    function comesBack() {
      try {
        var left = (sessionStorage.getItem(KEY) || "").split(":");
        sessionStorage.removeItem(KEY);
        return left[0] === chat && Date.now() - Number(left[1]) < WITHIN;
      } catch (e) { return false; }
    }
    function ours(form) { return form && (isOpen() || form.hasAttribute("data-order-panel-after")); }     // a reply to the client with the panel open: the panel stays too
    document.addEventListener("submit", function (e) { if (ours(e.target)) remember(); }, true);
    document.addEventListener("change", function (e) {                     // data-autosubmit calls form.submit(): no submit event
      var form = e.target.closest && e.target.closest("form[data-autosubmit]");
      if (ours(form)) remember();
    }, true);
    document.addEventListener("click", function (e) {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;        // a link in a new tab stays a link
      if (e.target.closest && e.target.closest("[data-order-panel-open]")) { e.preventDefault(); open(); }
      else if (e.target.closest && e.target.closest("[data-order-panel-close]")) close();
    });
    document.addEventListener("keydown", function (e) {                    // first of all the Esc listeners: an open window, menu or list of suggestions closes first
      if (e.key !== "Escape" || !isOpen()) return;
      if (document.querySelector(".modal-backdrop.is-open, details.menu[open], details.msel-box[open], #bell-pop:not([hidden])") || panel.querySelector(".suggest:not([hidden]) li:not(.s-empty)")) return;
      if (e.target.closest && e.target.closest(".topbar")) return;         // the search of the top bar has its own Esc
      close();
    }, true);
    window.addEventListener("popstate", sync);
    if (comesBack() && window.location.hash !== MARK) history.replaceState(history.state, "", MARK);
    panel.style.transition = "none";                                       // a page that opens with the panel does not slide it in
    sync();
    flashes();
    loading = false;
    window.requestAnimationFrame(function () { window.requestAnimationFrame(function () { panel.style.transition = ""; }); });
  })();
  // 11) Заказ: поиск позиции по коду или названию. Подсказки с остатком и ценой объявления; выбор подставляет код и цену (её можно поменять).
  document.querySelectorAll("[data-item-find]").forEach(function (wrap) {
    var input = wrap.querySelector("[data-find-text]"), code = wrap.querySelector("[data-find-code]"), list = wrap.querySelector(".suggest"), row = wrap.closest("[data-item-row]");
    var price = row && row.querySelector("[data-find-price]"), timer = null, asked = "", items = [], active = -1, autoPrice = "";   // the price of this row, not of the page
    var auto = row && row.querySelector("[data-find-auto]");      // the price the list put in the field goes with it: kept as it is, the server prices it again
    function remember() { if (auto) auto.value = autoPrice; }      // by the account of the window when it is saved
    if (auto && price && auto.value && price.value === auto.value) autoPrice = auto.value;      // a window back with an error, or after «Назад»
    function close() { list.hidden = true; active = -1; }
    function mark() {
      Array.prototype.forEach.call(list.children, function (li, i) { li.setAttribute("aria-selected", i === active ? "true" : "false"); });
    }
    function deal() {                                               // the deal of the same window: a deal of the point's stock is offered «шина с точки» too
      var form = wrap.closest("form"), kind = form && form.querySelector('select[name="deal_kind"]');
      return kind && kind.value === "stock" ? "stock" : "";
    }
    function pick(i) {
      var it = items[i];
      if (!it) return;
      if (it.point) {                                               // the price is the manager's: none in the panel, and not the one an earlier pick brought
        input.value = asked = it.name; code.value = it.goods_id;
        if (price && autoPrice && price.value === autoPrice) price.value = "";
        autoPrice = ""; remember(); close(); if (price) price.focus(); return;
      }
      input.value = asked = it.name + " · " + it.size; code.value = it.goods_id;
      if (price && it.price != null && (price.value === "" || price.value === autoPrice)) { price.value = autoPrice = String(Math.round(it.price)); }
      remember(); close();
      if (price) price.focus();
    }
    function show(found) {
      items = found; active = -1; list.innerHTML = "";
      if (!found.length) {
        var none = document.createElement("li"); none.className = "s-empty"; none.textContent = "Нет позиций по этому запросу";
        list.appendChild(none);
      }
      found.forEach(function (it, i) {
        var li = document.createElement("li"), name = document.createElement("span"), meta = document.createElement("span"), cost = document.createElement("span");
        li.setAttribute("role", "option");
        name.className = "s-name"; name.textContent = it.point ? "«" + it.name + "»" : it.name;
        meta.className = "s-meta"; meta.textContent = it.point ? "шина с точки, нет в выгрузке WebMIM" : it.size + " · остаток " + it.stock + " · код " + it.goods_id + (it.oth ? " · " + it.oth : "");
        cost.className = "s-price"; cost.textContent = it.point ? "впишите цену" : (it.price != null ? Math.round(it.price).toLocaleString("ru-RU") + " ₽" : (it.marks ? "нет цены — впишите" : "нет цены"));
        li.appendChild(name); li.appendChild(meta); li.appendChild(cost);
        if (it.marks && it.marks.length) {                            // ТЗ 94: the office may order it, the list says what it is not (a warning, not a block)
          var warn = document.createElement("span"); warn.className = "s-warn"; warn.textContent = "⚠ " + it.marks.join(" · ");
          li.appendChild(warn);
        }
        li.addEventListener("mousedown", function (e) { e.preventDefault(); pick(i); });
        list.appendChild(li);
      });
      list.hidden = false;
    }
    function address(q, kind) {                                     // the account of the window prices the list (the order, the chat; a new
      var url = wrap.getAttribute("data-item-find"), form = wrap.closest("form"), more = "";     // window: its «Чат Авито» or its point)
      if (url.indexOf("?") < 0 && form) {
        ["avito_chat", "point_id"].forEach(function (name) {
          var f = form.querySelector('[name="' + name + '"]');
          if (f && f.value.trim()) more += "&" + name + "=" + encodeURIComponent(f.value.trim());
        });
      }
      return url + (url.indexOf("?") < 0 ? "?" : "&") + "q=" + encodeURIComponent(q) + (kind ? "&deal=" + kind : "") + more;
    }
    function ask() {
      var q = input.value.replace(/·/g, " ").trim(), kind = deal(), key = address(q, kind);     // another point or chat asks again
      if (q.length < 2) { close(); return; }
      if (key === asked) { list.hidden = false; return; }
      asked = key;
      fetch(key, {credentials: "same-origin"})
        .then(function (r) { if (!r.ok || r.redirected) throw new Error("find"); return r.json(); })
        .then(function (res) { if (asked === key && input.value.replace(/·/g, " ").trim() === q) show(res.items || []); })
        .catch(function () {                         // say it instead of an empty list: the manager would think there is nothing
          if (input.value.replace(/·/g, " ").trim() !== q) { asked = ""; return; }      // an old request: the field asks something else now
          asked = ""; items = []; list.innerHTML = "";
          var miss = document.createElement("li"); miss.className = "s-empty"; miss.textContent = "Нет связи с панелью: подсказки не загрузились, попробуйте ещё раз";
          list.appendChild(miss); list.hidden = false;
        });
    }
    input.addEventListener("input", function () {
      code.value = "";                                              // the text changed: the chosen position and the price it brought are no longer meant
      if (price && autoPrice && price.value === autoPrice) price.value = "";
      autoPrice = ""; remember();
      clearTimeout(timer); timer = setTimeout(ask, 250); });
    input.addEventListener("focus", function () { if (input.value.trim().length >= 2) ask(); });
    input.addEventListener("blur", function () { setTimeout(close, 150); });
    input.addEventListener("keydown", function (e) {
      if (list.hidden || !items.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
        mark();
      } else if (e.key === "Enter" && active >= 0) {
        e.preventDefault(); pick(active);
      } else if (e.key === "Escape") {
        close();
      }
    });
  });
  // 13) Окно заказа: теги плашками (Enter, запятая или уход с поля добавляют, ✕ убирает; уходят строкой через запятую вместе с окном)
  document.querySelectorAll("[data-tags]").forEach(function (box) {
    var field = box.querySelector("[data-tag-in]"), value = box.querySelector("[data-tag-value]");
    function tags() { return Array.prototype.map.call(box.querySelectorAll("[data-tag]"), function (t) { return t.getAttribute("data-tag"); }); }
    function sync() { value.value = tags().join(", "); }
    function add() {
      var text = field.value.replace(/,/g, " ").replace(/\s+/g, " ").trim().slice(0, 30);
      field.value = "";
      if (!text || tags().indexOf(text) >= 0) return;
      var chip = document.createElement("span"), x = document.createElement("button");
      chip.className = "owin-tag"; chip.setAttribute("data-tag", text); chip.textContent = text;
      x.type = "button"; x.className = "owin-tag-x"; x.setAttribute("data-tag-x", ""); x.setAttribute("aria-label", "Убрать тег «" + text + "»"); x.innerHTML = X_ICON;
      chip.appendChild(x); box.insertBefore(chip, field); sync();
    }
    field.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); }        // Enter here adds a tag, it does not send the window
      else if (e.key === "Backspace" && !field.value) {
        var all = box.querySelectorAll("[data-tag]");
        if (all.length) { all[all.length - 1].remove(); sync(); }
      }
    });
    field.addEventListener("input", function (e) {                  // picked in the list of known tags; a phone's autocorrect is not a pick
      if (e.inputType && e.inputType !== "insertReplacementText") return;
      var known = field.list ? Array.prototype.map.call(field.list.options, function (o) { return o.value; }) : [];
      if (known.indexOf(field.value) >= 0) add();
    });
    field.addEventListener("blur", add);
    box.addEventListener("click", function (e) {
      var x = e.target.closest && e.target.closest("[data-tag-x]");
      if (x) { x.closest("[data-tag]").remove(); sync(); field.focus(); }
    });
    if (value.form) value.form.addEventListener("submit", add);                // a tag typed but not yet added goes too
  });

  // 13e) Окно заказа: клиент, телефон, точка, тип сделки и ответственный сохраняются сами (решение владельца 2026-11-02) — имя через
  // 2 с после ввода и при уходе с поля, телефон только при уходе с поля (data-autosave-whole: десять цифр недописанного номера — уже «номер»,
  // заказ ушёл бы к чужому клиенту), список сразу при выборе; рядом «сохранено» или ошибка. Права и проверки те же, что у «Сохранить»
  // (/orders/<id>/autosave); ответ даёт сохранённое значение, оно уходит в «was» окна, чтобы «Сохранить» потом сравнивал с ним
  //     «Дата доставки» (2026-11-11): только целая дата (набор с клавиатуры в Chrome проходит через «02» до «25», и каждая — уже дата),
  //     через 2 с после последней смены или при уходе с поля; после записи «Заказ поставщику» и «Оформить в WebMIM» перечитываются со
  //     страницы заказа (новая дата в «Подтверждении», новый отпечаток seen), открытое окно «Подтверждение» остаётся открытым с новыми
  //     данными; пока не перечитано, «Подтвердить» закрыта. Сервер по-прежнему отказывает, если данные поменялись после показа окна
  function supplierBusy(on) {
    document.querySelectorAll("form[data-supplier-go] button:not([data-close-modal])").forEach(function (b) { b.disabled = on; });
  }
  function supplierRefresh(page, mark) {             // the parts of the page that the date changes, read again from the page itself
    return fetch(page, {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
      .then(function (r) { if (!r.ok || r.redirected) throw new Error("page"); return r.text(); })
      .then(function (html) {
        var fresh = new DOMParser().parseFromString(html, "text/html");
        var sec = document.getElementById("supplier"), newSec = fresh.getElementById("supplier");
        var win = document.getElementById("supplier-window"), newWin = fresh.getElementById("supplier-window");
        var open = !!(win && win.classList.contains("is-open"));
        if (sec && newSec) { newSec = document.importNode(newSec, true); sec.replaceWith(newSec); sec = newSec; }
        if (win) win.remove();                       // gone from the page (a ✗ now): the window closes, «Заказ поставщику» says why
        if (newWin && sec) { newWin = document.importNode(newWin, true); if (open) newWin.classList.add("is-open"); sec.after(newWin); }
        var wm = document.querySelector("[data-owin-wm]"), newWm = fresh.querySelector("[data-owin-wm]");
        if (wm && newWm) wm.replaceWith(document.importNode(newWm, true));
      })
      .catch(function () { supplierBusy(false); mark("сохранено; обновите страницу перед заказом поставщику", true); });
  }
  document.querySelectorAll("form[data-owin]").forEach(function (form) {
    var fields = form.querySelectorAll("[data-autosave]"), was = form.querySelector("input[name=was]"), csrf = form.querySelector("input[name=csrf]");
    var url = String(form.getAttribute("action") || "").replace(/\/save$/, "/autosave");
    if (!fields.length || !was || !csrf || !/\/autosave$/.test(url)) return;
    fields.forEach(function (field) {
      var saved = field.value, busy = false, again = false, timer = null, hide = null, mark = document.createElement("span");
      mark.className = "hint"; mark.setAttribute("data-autosave-mark", ""); mark.setAttribute("aria-live", "polite");
      (field.closest(".field") || field.parentNode).appendChild(mark);
      function show(text, bad) {
        clearTimeout(hide);
        mark.textContent = text; mark.className = bad ? "hint hint--err" : "hint text-ok";
        if (bad) mark.setAttribute("role", "alert"); else mark.removeAttribute("role");
        if (!bad && text) hide = setTimeout(function () { mark.textContent = ""; }, 3000);
      }
      var isDate = field.type === "date";
      function whole() {                                                    // a date: empty (cleared) or whole, as orders._clean takes it
        if (!isDate) return true;
        if (field.validity && field.validity.badInput) return false;        // half typed: the browser gives "" for it
        var m = /^(\d{4})-\d{2}-\d{2}$/.exec(field.value);
        return field.value === "" || (!!m && +m[1] >= 2020 && +m[1] <= 2100);
      }
      function save(leaving) {
        clearTimeout(timer);
        if (!whole()) { if (leaving === true) show("Не сохранено: дата не полная", true); return; }
        if (field.value === saved) { if (mark.getAttribute("role") === "alert") show("", false); return; }   // typed back: nothing to save
        if (busy) { again = true; return; }                                 // one request a field at a time: the newest value goes after it
        busy = true;
        if (isDate) supplierBusy(true);
        var value = field.value, data = new FormData();
        data.append("csrf", csrf.value); data.append("was", was.value); data.append("field", field.name); data.append(field.name, value);
        show("сохраняю…", false);
        fetch(url, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
          .then(function (r) {
            if (r.redirected) return {ok: false, error: "вход истёк, обновите страницу и войдите снова"};      // /login answers the fetch
            return r.json().catch(function () {
              return {ok: false, error: r.status === 403 ? "нет права менять заказ" : r.status === 400 ? "обновите страницу" : "ошибка сервера (" + r.status + ")"};
            });
          })
          .then(function (res) {
            if (!res.ok) { if (isDate) supplierBusy(false); show("Не сохранено: " + (res.error || "ошибка"), true); return; }
            saved = value;
            try { var shown = JSON.parse(was.value); shown[field.name] = res.value; was.value = JSON.stringify(shown); } catch (e) { /* «Сохранить» takes all */ }
            show("сохранено", false);
            var fact = document.querySelector('[data-head-fact="' + field.name + '"]');          // the head of the order names the client and the point
            if (fact) fact.title = fact.textContent = field.tagName === "SELECT" ? field.options[field.selectedIndex].text : value.trim() || "Клиент без имени";
            if (isDate) return supplierRefresh(url.replace(/\/autosave$/, ""), show);
          })
          .catch(function () { if (isDate) supplierBusy(false); show("Не сохранено: проверьте соединение", true); })
          .then(function () { busy = false; if (again) { again = false; save(); } });
      }
      if (field.tagName === "SELECT") {
        field.addEventListener("change", save);
      } else if (isDate) {                                                  // each key of a typed date is a «change»: wait for the last
        var later = function () { clearTimeout(timer); timer = setTimeout(save, 2000); };
        field.addEventListener("input", later);
        field.addEventListener("change", later);
        field.addEventListener("blur", function () { save(true); });
      } else {
        if (!field.hasAttribute("data-autosave-whole")) field.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(save, 2000); });
        field.addEventListener("change", save);
        field.addEventListener("blur", save);
      }
    });
  });
  // 13f) Бесшовность (2026-11-28): раскрытый или свёрнутый блок <details data-remember="ключ"> остаётся таким же после обновления страницы
  //      и кнопок (один ключ — одно состояние на всех страницах вкладки: «Дополнительно» во всех карточках заказов, «Все этапы» точки).
  //      Ответ клиенту, набранный и ещё не отправленный, возвращается в поле чата после обновления; после «Отправить» черновик удаляется
  //      Не ушло — текст отправки лежит в localStorage (ключ на чат), панель помечает форму data-unsent, и он возвращается в поле; пометки
  //      нет (ушло или могло уйти) — текст стирается. Раньше он лежал в cookie, и три длинных ответа её переполняли (2026-12-26).
  (function () {
    var OPEN = "tires.details-open", DRAFT = "tires.chat-draft:", UNSENT = "tires.chat-unsent:";
    function opened() { try { return JSON.parse(sessionStorage.getItem(OPEN) || "{}") || {}; } catch (e) { return {}; } }
    var kept = opened();
    document.querySelectorAll("details[data-remember]").forEach(function (d) {
      var key = d.getAttribute("data-remember");
      if (!key || typeof kept[key] !== "boolean") return;
      if (!kept[key] && d.querySelector && d.querySelector("[aria-invalid=true]")) return;     // a field's error inside (5a): it stays in sight
      d.open = kept[key];
    });
    document.addEventListener("toggle", function (e) {                 // toggle does not bubble: caught on its way down
      var d = e.target, key = d && d.tagName === "DETAILS" && d.getAttribute("data-remember");
      if (!key) return;
      var all = opened();
      all[key] = !!d.open;
      try { sessionStorage.setItem(OPEN, JSON.stringify(all)); } catch (err) { /* private mode: the block as the page shows it */ }
    }, true);
    function draftKey(area) {                                          // the reply of one chat: the same in «Чаты» and in the order card
      var form = area && area.tagName === "TEXTAREA" && area.name === "text" && area.form;
      return form && form.matches && form.matches("form[data-photo-form]") ? DRAFT + form.getAttribute("action") : null;
    }
    function keepUnsent(form, text) {                                  // the text of the last «Отправить» of the chat; "" — nothing to keep
      var key = UNSENT + form.getAttribute("action");
      try { if (text) localStorage.setItem(key, text); else localStorage.removeItem(key); } catch (e) { /* private mode */ }
    }
    document.querySelectorAll('form[data-photo-form] textarea[name="text"]').forEach(function (area) {
      var text = null, unsent = null, refused = area.form.getAttribute("data-unsent") === "1";
      try { text = sessionStorage.getItem(draftKey(area)); } catch (e) { text = null; }
      try { unsent = localStorage.getItem(UNSENT + area.form.getAttribute("action")); } catch (e) { unsent = null; }
      if (!refused) keepUnsent(area.form, "");
      else if (area.value) keepUnsent(area.form, area.value);          // the panel gave the text of an old cookie, once
      if (!area.value && (text || (refused && unsent))) area.value = text || unsent;
    });
    document.addEventListener("input", function (e) {
      var key = draftKey(e.target);
      if (!key) return;
      try { if (e.target.value) sessionStorage.setItem(key, e.target.value); else sessionStorage.removeItem(key); } catch (err) { /* private mode */ }
      if (!e.target.value) keepUnsent(e.target.form, "");               // cleared by hand: it does not come back
    });
    document.addEventListener("submit", function (e) {
      var form = e.target;
      if (!form.matches || !form.matches("form[data-photo-form]")) return;
      try { sessionStorage.removeItem(DRAFT + form.getAttribute("action")); } catch (err) { /* private mode */ }
      var area = form.elements && form.elements.text;
      if (area && !form.elements.again) keepUnsent(form, area.value);
    }, true);
  })();

  // 13c) Карточка заказа (ТЗ №87) держит место прокрутки: F5, «Сохранить», смена этапа (страница грузится снова с того же адреса) — то же место;
  //     вход из другого места — сверху; явный якорь (#webmim-parts, #items…) — туда, куда он ведёт, кроме F5
  (function () {
    var KEY = "card-place", path = window.location.pathname + window.location.search;
    if (!document.querySelector("[data-keep-place]")) {       // another page between two visits: the next visit to the card starts at its top
      try { sessionStorage.removeItem(KEY); } catch (e) { /* no storage: nothing kept */ }
      return;
    }
    function pageBox() {                                    // one scroll (the owner 2026-11-28): the window scrolls the page, on a computer and a phone
      return document.scrollingElement || document.documentElement;
    }
    var mark = null, moved = false, nav = window.performance && performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
    try { mark = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { mark = null; }
    var again = !!mark && mark.path === path && typeof mark.top === "number";
    function put() { if (again && !moved) pageBox().scrollTop = mark.top; }
    if (again && (!window.location.hash || (nav && nav.type === "reload"))) {
      put();
      ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (type) { window.addEventListener(type, function () { moved = true; }, {once: true, passive: true}); });
      window.addEventListener("load", put);                 // photos above push the place down: put it again unless the person scrolled
    }
    window.addEventListener("pagehide", function () {
      try { sessionStorage.setItem(KEY, JSON.stringify({path: path, top: pageBox().scrollTop})); } catch (e) { /* private mode: the card opens at its top */ }
    });
  })();

  // 13a) Заказ: ссылка на часть страницы (#wants после правки строки «Что нужно клиенту») раскрывает её, если она свёрнута
  //      и при щелчке по ссылке на этой же странице (#intercity у метки «В другой город»)
  (function () {
    function openPart() {
      var part = location.hash && document.getElementById(location.hash.slice(1));
      if (part && part.tagName === "DETAILS") part.open = true;
    }
    openPart();
    window.addEventListener("hashchange", openPart);
    document.addEventListener("click", function (e) {                 // the same #part again: no hashchange, the part folded by hand opens
      var a = e.target.closest && e.target.closest('a[href^="#"]');
      if (a && a.getAttribute("href") === location.hash) openPart();
    });
  })();

  // 13d) Списки и разделы (ТЗ №90): фильтр, вкладка, кнопка или F5 грузят ту же страницу снова — она остаётся на том же месте прокрутки,
  //      а не прыгает наверх. Только тот же адрес без учёта параметров (фильтры меняют их) и только после действия на самой странице
  //      (отправка формы, выбор в фильтре, ссылка на эту же страницу) или F5; вход из другого места — сверху. Другая страница выдачи
  //      (?page=), якорь в адресе и ошибка у поля — как прежде. Карточка заказа держит место сама (13c), «Чаты» — своё место списка.
  //      «Рабочее место» точки — тоже (2026-11-28: после «Принял/Выдал» не прыгает наверх).
  (function () {
    var KEY = "list-place", path = window.location.pathname, armed = false, mark = null;
    try { mark = JSON.parse(sessionStorage.getItem(KEY) || "null"); sessionStorage.removeItem(KEY); } catch (e) { mark = null; }
    if (document.querySelector("[data-keep-place], [data-no-keep-place], .chats-list")) return;
    // «Рабочее место» (2026-11-28): after «Принял», «Выдал» and its other presses it stays where it was, as every list; its quiet refresh
    // (notify.js, location.replace: not a press, not F5) puts its own place back (tires.mypoint.scroll), this block leaves it alone
    function pageBox() {                                    // the same box as 13c: the window (one scroll, 2026-11-28)
      return document.scrollingElement || document.documentElement;
    }
    function samePage(a) {                                  // a link to this very page: another filter or tab, not another page of the list (nav.pager),
      if (!a || a.target === "_blank" || a.hasAttribute("download") || a.closest(".pager, .sidebar, [data-sec]")) return false;   // nor the menu's section
      var to;
      try { to = new URL(a.href, window.location.href); } catch (e) { return false; }
      if (to.origin !== window.location.origin || to.pathname !== path) return false;
      return to.search !== window.location.search || !to.hash;          // only an anchor of this page: no new page at all
    }
    window.addEventListener("submit", function (e) { if (!e.defaultPrevented) armed = true; });     // last of all: a window that asks first (5b) sends again
    document.addEventListener("change", function (e) { if (e.target.closest && e.target.closest("form[data-autosubmit], details.msel-box")) armed = true; }, true);
    document.addEventListener("click", function (e) {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;        // a link in a new tab leaves this page where it is
      if (samePage(e.target.closest && e.target.closest("a[href]"))) armed = true;
    }, true);
    window.addEventListener("pagehide", function () {
      try { sessionStorage.setItem(KEY, JSON.stringify({path: path, top: pageBox().scrollTop, keep: armed})); } catch (e) { /* private mode: the page opens at its top */ }
    });
    var nav = window.performance && performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
    var reload = !!nav && nav.type === "reload";
    if (nav && nav.type !== "navigate" && !reload) return;  // «Назад» / «Вперёд»: the browser's own place
    if (!mark || mark.path !== path || typeof mark.top !== "number" || !(mark.keep || reload)) return;
    if ((window.location.hash && !reload) || document.querySelector("[aria-invalid=true]")) return;     // an anchor or a field's error: there
    var moved = false;
    function put() { if (!moved) pageBox().scrollTop = mark.top; }
    put();
    ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (type) { window.addEventListener(type, function () { moved = true; }, {once: true, passive: true}); });
    window.addEventListener("load", put);                   // photos above push the place down: put it again unless the person scrolled
    var msgs = document.querySelector(".page > .msgs"), boxed = pageBox();
    var top = boxed === document.scrollingElement || boxed === document.documentElement ? 0 : boxed.getBoundingClientRect().top;
    if (!pageToast || !msgs || msgs.getBoundingClientRect().bottom > top) return;    // the answer is in sight at the top: nothing more
    msgs.querySelectorAll(":scope > .flash").forEach(function (note) {   // out of sight: as a toast too; one with a link stays only at the top
      if (!note.querySelector("a")) pageToast(note.textContent.trim(), note.classList.contains("flash--err") ? "err" : "ok");
    });
  })();

  // 13b) Новый заказ: «+» переносит позицию из полей в список (код, текст, шт., цена уходят скрытыми полями), ✕ убирает, итог пересчитывается.
  //      Без «+» заполненные поля уходят как одна позиция: окно работает и без этого блока.
  function typedAmount(text) {                                       // the same reading as amounts.parse_amount: «1.500» is 1500, «1234,50» is 1234.5
    var s = String(text).replace(/[\s  ₽]/g, "");
    if (!/^[\d.,]+$/.test(s)) return NaN;
    if (s.indexOf(".") >= 0 && s.indexOf(",") >= 0) {
      var last = Math.max(s.lastIndexOf("."), s.lastIndexOf(","));
      s = s.slice(0, last).replace(/[.,]/g, "") + "." + s.slice(last + 1);
    } else if (/^\d{1,3}([.,]\d{3})+$/.test(s) && s.charAt(0) !== "0") {
      s = s.replace(/[.,]/g, "");
    } else if ((s.match(/[.,]/g) || []).length > 1) {
      return NaN;
    }
    return parseFloat(s.replace(",", "."));
  }
  function rub(n) { return n.toLocaleString("ru-RU", {maximumFractionDigits: 2}) + " ₽"; }
  document.querySelectorAll("[data-item-new]").forEach(function (row) {
    var form = row.closest("form"), list = form.querySelector("[data-item-list]"), total = form.querySelector("[data-item-total]");
    var text = row.querySelector("[data-find-text]"), code = row.querySelector("[data-find-code]"), qty = row.querySelector("[data-find-qty]"), price = row.querySelector("[data-find-price]");
    var auto = row.querySelector("[data-find-auto]");
    function recount() {
      var lines = list.querySelectorAll("[data-item-line]"), sum = 0, open = 0;
      Array.prototype.forEach.call(lines, function (line) {
        var v = line.querySelector("[data-sum]").getAttribute("data-sum");
        if (v === "") open += 1; else sum += parseFloat(v);
      });
      total.textContent = "";
      if (!lines.length) {
        var none = document.createElement("span"); none.className = "muted"; none.textContent = "Позиций пока нет.";
        total.appendChild(none); return;
      }
      var b = document.createElement("b"); b.textContent = rub(Math.round(sum * 100) / 100);
      total.appendChild(document.createTextNode("Итого: ")); total.appendChild(b);
      if (open) { var note = document.createElement("span"); note.className = "muted"; note.textContent = " без позиций по цене панели"; total.appendChild(document.createTextNode(" ")); total.appendChild(note); }
    }
    function cell(tr, cls) { var td = document.createElement("td"); td.className = cls; tr.appendChild(td); return td; }
    function hidden(td, name, v) { var i = document.createElement("input"); i.type = "hidden"; i.name = name; i.value = v; td.appendChild(i); }
    function add() {
      var t = text.value.trim(), c = code.value.trim(), n = qty.value.trim(), p = price.value.trim();
      fine();
      if (!t && !c) return false;
      if (!/^\d+$/.test(n) || +n < 1 || +n > 100) { qty.setCustomValidity("Количество: целое число от 1 до 100."); qty.reportValidity(); return false; }
      var unit = p ? typedAmount(p) : null;
      if (p && !(unit > 0 && unit <= 1000000)) { price.setCustomValidity("Цена за шт.: число больше нуля."); price.reportValidity(); return false; }
      if (c === "point" && !p) { price.setCustomValidity("Шина с точки: впишите цену за шт., в панели её цены нет."); price.reportValidity(); return false; }
      var tr = document.createElement("tr"), name = cell(tr, "owin-iname"), many = cell(tr, "owin-iqty"), sum = cell(tr, "num owin-isum"), xs = cell(tr, "owin-ix");
      tr.setAttribute("data-item-line", "");
      name.textContent = t || c;
      if (c === "point") { var tag = document.createElement("div"), badge = document.createElement("span"); badge.className = "badge badge--neutral"; badge.textContent = "с точки · нет в выгрузке"; tag.appendChild(badge); name.appendChild(tag); }
      else if (c) { var mono = document.createElement("div"); mono.className = "mono owin-code"; mono.textContent = c; name.appendChild(mono); }
      hidden(name, "item_goods_id", c); hidden(name, "item_query", t); hidden(name, "item_qty", n); hidden(name, "item_sale_unit", p); hidden(name, "item_sale_auto", auto ? auto.value : "");
      many.textContent = n + " шт × " + (p ? rub(unit) : "цена из панели");
      sum.setAttribute("data-sum", p ? String(Math.round(unit * +n * 100) / 100) : "");
      sum.textContent = p ? rub(Math.round(unit * +n * 100) / 100) : "—";
      var x = document.createElement("button");
      x.type = "button"; x.className = "icon-btn"; x.setAttribute("data-item-x", ""); x.title = "Убрать из списка"; x.setAttribute("aria-label", "Убрать " + (t || c)); x.innerHTML = X_ICON;
      xs.appendChild(x);
      list.appendChild(tr);
      text.value = ""; price.value = ""; qty.value = "4";
      text.dispatchEvent(new Event("input"));                        // the finder forgets the chosen code and the price it brought
      recount();
      return true;
    }
    function fine() { qty.setCustomValidity(""); price.setCustomValidity(""); }   // a refusal is about this position only: any change takes it away
    [text, qty, price].forEach(function (f) { f.addEventListener("input", fine); });
    row.querySelector("[data-item-plus]").addEventListener("click", function () { if (add()) text.focus(); else if (!text.value.trim()) text.focus(); });
    row.addEventListener("keydown", function (e) {
      if (e.key !== "Enter" || e.defaultPrevented || !e.target.matches("input")) return;
      e.preventDefault();                                            // Enter in the fields of a position puts it in the list, it does not make the order yet
      if (add()) text.focus();
    });
    list.addEventListener("click", function (e) {
      var x = e.target.closest && e.target.closest("[data-item-x]");
      if (x) { x.closest("[data-item-line]").remove(); recount(); }
    });
    form.addEventListener("submit", function (e) {
      if ((text.value.trim() || code.value.trim()) && !add()) { e.preventDefault(); e.stopImmediatePropagation(); }   // a wrong position stops the send, it is shown at its field
    });
  });
  // 13c) Позиция заказа: «Закупка за N шт» = закупка за 1 шт × шт. строки, пересчёт при вводе. Закупку сохраняет уход с поля (2026-12-12):
  //      «Сохранено» рядом, ошибка — текстом, значение возвращается; без скрипта — кнопка «Сохранить закупку»
  document.querySelectorAll("[data-buy]").forEach(function (buy) {
    var unit = buy.querySelector("[data-buy-unit]"), qty = document.querySelector('input[name="qty"][form="' + buy.getAttribute("data-buy-qty-form") + '"]');
    var state = buy.querySelector("[data-buy-state]"), btn = buy.querySelector("[data-buy-btn]"), busy = false, pending = false;
    function recount() {
      var n = qty ? parseInt(qty.value, 10) : NaN, price = unit ? typedAmount(unit.value) : NaN;
      buy.querySelector("[data-buy-qty]").textContent = isFinite(n) && n > 0 ? n : "?";
      if (unit) buy.querySelector("[data-buy-sum]").textContent = isFinite(n) && n > 0 && isFinite(price) && price > 0 ? Math.round(n * price).toLocaleString("ru-RU") + " ₽" : "—";
    }
    if (qty) qty.addEventListener("input", recount);
    if (!unit) return;
    unit.addEventListener("input", recount);
    if (!buy.hasAttribute("data-buy-save") || !window.fetch || !window.FormData) return;
    var form = document.getElementById(unit.getAttribute("form"));
    if (!form) return;
    if (btn) btn.hidden = true;
    function say(text, bad) { if (state) { state.textContent = text; state.style.color = bad ? "var(--danger, #b42318)" : "var(--ok, #067647)"; } }
    function save() {
      var value = unit.value.trim();
      if (busy) { pending = true; say("Сохраним после текущего…", false); return; }   // a left field: the answer re-sends it (2026-12-14)
      if (value === unit.getAttribute("data-buy-was")) return;
      if (!value) { unit.value = unit.getAttribute("data-buy-was"); recount(); say("Закупку нельзя оставить пустой", true); return; }
      busy = true; say("Сохраняем…", false);
      var sent = value, data = new FormData(form); data.append("supplier_price", value);
      function done() { busy = false; var again = pending && unit.value.trim() !== sent; pending = false; if (again) save(); }    // left meanwhile: save it too
      fetch(form.action, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { return signedIn(r).json(); })
        .then(function (res) {
          var typed = unit.value.trim() !== sent;
          if (!res.ok) {
            if (!typed) { unit.value = unit.getAttribute("data-buy-was"); recount(); }
            say(res.text || "Не сохранено", true); done(); return;
          }
          if (typeof res.price === "number") {
            var shown = String(Math.round(res.price * 100) / 100).replace(".", ",");
            unit.setAttribute("data-buy-was", shown);
            if (!typed) { unit.value = shown; recount(); }
          }
          say(res.text === "Сохранено" ? "Сохранено ✓ · обновите страницу, чтобы пересчитать прибыль" : res.text, false);
          if (res.hand && !buy.querySelector("[data-buy-hand]")) {
            var mark = document.createElement("span"); mark.className = "badge badge--neutral"; mark.setAttribute("data-buy-hand", ""); mark.textContent = "вручную";
            buy.insertBefore(mark, state); buy.insertBefore(document.createTextNode(" "), state);
          }
          done();
        })
        .catch(function (err) { say(whyNot(err, "Нет связи: закупка не сохранена"), true); if (err && err.signedOut) busy = pending = false; else done(); });
    }
    unit.addEventListener("change", save);
    unit.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); unit.blur(); } });
  });
  // 13d) Возврат: пустая «Сумма возврата» по типу (поставщику — закупка, клиенту — продажа; суммы в data-suggest-*). Окно «Отмена или
  //      возврат» подставляет её в поле, смена типа меняет подставленную, набранную руками не трогает. Окно заказа только показывает
  //      подсказку серым (data-return-amount="hint"): любая его кнопка шлёт всю форму, подставленное сохранилось бы без «Сохранить»
  document.querySelectorAll("[data-return-amount]").forEach(function (amount) {
    var kind = amount.form && amount.form.elements.namedItem("return_kind"), hint = amount.getAttribute("data-return-amount") === "hint";
    if (!kind) return;
    amount.addEventListener("input", function () {
      if (amount.value.trim()) amount.removeAttribute("data-auto"); else amount.setAttribute("data-auto", "");   // стёрта — снова подсказка
    });
    kind.addEventListener("change", function () {
      var suggest = amount.getAttribute("data-suggest-" + kind.value) || "";
      if (hint) amount.placeholder = suggest;
      else if (amount.hasAttribute("data-auto")) amount.value = suggest;
    });
  });
  // 12) «Отправить клиенту?»: готовый текст задачи уходит в чат Авито только по нажатию «Отправить»; при сбое окно остаётся с текстом и ошибкой
  function focusSend(win) {
    var area = win.querySelector("textarea:not([readonly])");
    if (area) { area.focus(); area.setSelectionRange(area.value.length, area.value.length); }   // a correction is typed at the end, not before the text
  }
  document.querySelectorAll(".send-window.is-open").forEach(focusSend);
  // the board has no page of the order: the same window is drawn from the answer of the move (text only, never markup); closed, the board reloads
  // s.more: other messages of the order wait too (to the point): a link to the window «Сообщения по заказу» of the card; without s.url only that
  window.tiresSendWindow = function (s, csrf) {
    function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
    function hidden(name, value) { var i = el("input"); i.type = "hidden"; i.name = name; i.value = value; return i; }
    function moreLink() {
      var p = el("p", "small"), a = el("a", "btn btn--secondary btn--sm", "Открыть сообщения заказа");
      a.href = s.more; a.setAttribute("data-messages-link", "");
      p.appendChild(el("span", null, "Ждут ещё: " + (s.others || []).join("; ") + ". ")); p.appendChild(a);
      return p;
    }
    if (!s.url) {
      var box = el("div", "modal-backdrop send-window is-open"), dlg = el("div", "modal"), top = el("div", "modal-head"), hh = el("h3", null, "Сообщения по заказу №" + s.card);
      var close = el("button", "icon-btn ml-auto"), inner = el("div", "modal-body stack"), bottom = el("div", "modal-foot"), wait = el("button", "btn btn--secondary", "Позже");
      box.id = "order-messages-" + s.card; box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-labelledby", box.id + "-h");
      hh.id = box.id + "-h"; close.type = "button"; close.innerHTML = X_ICON; close.setAttribute("data-close-modal", ""); close.setAttribute("aria-label", "Закрыть");
      wait.type = "button"; wait.setAttribute("data-close-modal", "");
      top.appendChild(hh); top.appendChild(close); inner.appendChild(moreLink()); bottom.appendChild(wait);
      dlg.appendChild(top); dlg.appendChild(inner); dlg.appendChild(bottom); box.appendChild(dlg); document.body.appendChild(box);
      new MutationObserver(function () { if (!box.classList.contains("is-open")) window.location.reload(); }).observe(box, {attributes: true, attributeFilter: ["class"]});
      return;
    }
    var win = el("div", "modal-backdrop send-window is-open"), modal = el("div", "modal"), form = el("form");
    win.id = "send-task-" + s.task; win.setAttribute("role", "dialog"); win.setAttribute("aria-modal", "true"); win.setAttribute("aria-labelledby", win.id + "-h");
    form.method = "post"; form.action = s.url; form.setAttribute("data-send-task", "");
    form.appendChild(hidden("csrf", csrf)); form.appendChild(hidden("chat", s.chat)); form.appendChild(hidden("back", "/orders"));
    var head = el("div", "modal-head"), h = el("h3", null, "Отправить клиенту?"), x = el("button", "icon-btn ml-auto");
    h.id = win.id + "-h"; x.type = "button"; x.innerHTML = X_ICON; x.setAttribute("data-close-modal", ""); x.setAttribute("aria-label", "Закрыть");
    head.appendChild(h); head.appendChild(x);
    var body = el("div", "modal-body stack"), label = el("label", "field"), area = el("textarea", "textarea");
    body.appendChild(el("p", "small", (s.client || "Клиент без имени") + " · чат " + s.ref + " · " + s.title));
    area.name = "text"; area.rows = 10; area.maxLength = 2000; area.required = true; area.value = s.body;
    label.appendChild(el("span", "label", "Текст сообщения (можно поправить)")); label.appendChild(area); body.appendChild(label);
    var err = el("p", "small text-err"); err.setAttribute("data-send-error", ""); err.setAttribute("role", "alert"); err.hidden = true; body.appendChild(err);
    if (s.more) body.appendChild(moreLink());
    body.appendChild(el("p", "small muted", "«Не сейчас»: сообщение подождёт в заказе №" + s.card + ", в «Сообщениях по заказу»."));
    var foot = el("div", "modal-foot"), later = el("button", "btn btn--secondary", "Не сейчас"), go = el("button", "btn btn--primary", "Отправить");
    later.type = "button"; later.setAttribute("data-close-modal", ""); go.setAttribute("data-send-button", "");
    foot.appendChild(later); foot.appendChild(go);
    form.appendChild(head); form.appendChild(body); form.appendChild(foot); modal.appendChild(form); win.appendChild(modal);
    document.body.appendChild(win);
    new MutationObserver(function () { if (!win.classList.contains("is-open")) window.location.reload(); }).observe(win, {attributes: true, attributeFilter: ["class"]});
    focusSend(win);
  };
  document.addEventListener("click", function (e) {
    var opener = e.target.closest && e.target.closest("[data-open-modal]");
    if (!opener || opener.disabled) return;
    var win = document.getElementById(opener.getAttribute("data-open-modal"));
    if (!win) return;
    if (opener.tagName === "A") e.preventDefault();                 // a link of a menu («Отменить заказ…»): the window, not a jump down the page
    var menu = opener.closest("details.menu");
    if (menu) menu.removeAttribute("open");
    var part = opener.getAttribute("data-finish-part");              // «Ещё» → «Отмена…» / «Невыкуп…» / «Возврат поставщику…»: its own tab
    var tab = part && win.querySelector('[data-finish-tab][value="' + part + '"]');
    if (tab) tab.checked = true;
    win.classList.add("is-open"); focusSend(win);
  });
  // «Подключения → Google-таблица»: «Придумать» кладёт в поле случайный секрет и показывает его, чтобы скопировать в свойства скрипта
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-sheet-secret-new]");
    var field = b && document.querySelector("[data-sheet-secret]");
    if (!field || !window.crypto) return;
    var bytes = new Uint8Array(24);
    window.crypto.getRandomValues(bytes);
    field.value = Array.prototype.map.call(bytes, function (x) { return ("0" + x.toString(16)).slice(-2); }).join("");
    field.type = "text"; field.select();
  });
  if (window.location.hash === "#finish") {                         // /orders/<id>#finish: the window «Отмена или возврат» of the card
    var finishWin = document.getElementById("finish-window");
    if (finishWin) finishWin.classList.add("is-open");
  }
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.hasAttribute || !form.hasAttribute("data-send-task")) return;
    e.preventDefault();
    var button = form.querySelector("[data-send-button]"), error = form.querySelector("[data-send-error]");
    if (button.disabled) return;                                    // one press, one request: the server refuses a second send of the task anyway
    button.disabled = true; button.textContent = "Отправляю…"; error.hidden = true;
    fetch(form.action, {method: "POST", body: new FormData(form), credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
      .then(function (r) {
        if (r.redirected || r.status === 400) return {ok: false, message: "Сообщение не отправлено: страница устарела или вход истёк. Обновите страницу."};
        if (!r.ok) throw new Error("http " + r.status);
        return r.json();
      })
      .then(function (res) {
        if (res.ok) { window.location.reload(); return; }
        error.textContent = res.message; error.hidden = false;
        button.disabled = false; button.textContent = "Отправить";
      })
      .catch(function () {
        error.textContent = "Нет ответа от панели: неизвестно, ушло ли сообщение. Обновите страницу и проверьте чат, прежде чем отправлять ещё раз.";
        error.hidden = false; button.textContent = "Отправить";
        button.disabled = false;
      });
  });
  // «Сообщения по заказу»: кнопка сообщения или «Отправить оба» уходит одним запросом; ответ по каждому сообщению пишется под ним.
  // «Отправлено вручную» и «Пропустить» — обычная форма. Окно закрыли после отправки — страница перечитывается.
  document.addEventListener("submit", function (e) {
    var form = e.target, by = e.submitter;
    if (!form.hasAttribute || !form.hasAttribute("data-messages-form")) return;
    if (!by || by.hasAttribute("data-plain")) return;
    e.preventDefault();
    if (form.hasAttribute("data-busy")) return;                    // one press, one request: the server sends each message once anyway
    var buttons = [].slice.call(form.querySelectorAll("[data-send-one],[data-send-all]")), was = buttons.map(function (b) { return b.disabled; });
    var label = by.textContent, data = new FormData(form), all = form.querySelector("[data-send-error-all]");
    data.append(by.name, by.value);
    form.setAttribute("data-busy", ""); buttons.forEach(function (b) { b.disabled = true; }); by.textContent = "Отправляю…";
    form.querySelectorAll("[data-send-error]").forEach(function (p) { p.hidden = true; }); all.hidden = true;
    function done() {
      form.removeAttribute("data-busy"); by.textContent = label;
      buttons.forEach(function (b, i) { b.disabled = was[i] || !!b.closest("[data-sent]"); });
    }
    fetch(form.action, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
      .then(function (r) {
        if (r.redirected || r.status === 400 || r.status === 403) return {ok: false, results: [{task: null, ok: false, message: "Ничего не отправлено: страница устарела, вход истёк или нет права. Обновите страницу."}]};
        if (!r.ok) throw new Error("http " + r.status);
        return r.json();
      })
      .then(function (res) {
        if (res.ok) { window.location.reload(); return; }
        res.results.forEach(function (r) {
          var item = r.task != null && form.querySelector('[data-message="' + r.task + '"]'), p = item ? item.querySelector("[data-send-error]") : all;
          p.textContent = r.message; p.hidden = false; p.className = "small " + (r.ok ? "text-ok" : "text-err");
          if (r.ok && item) {
            item.setAttribute("data-sent", "");
            var ready = form.querySelector('input[name="ready"][value="' + r.task + '"]');
            if (ready) ready.remove();
            form.setAttribute("data-changed", "");
          }
        });
        done();
      })
      .catch(function () {
        all.textContent = "Нет ответа от панели: неизвестно, ушли ли сообщения. Обновите страницу и проверьте чат клиента и ВК точки, прежде чем отправлять ещё раз.";
        all.hidden = false; form.setAttribute("data-changed", ""); done();
      });
  });
  document.querySelectorAll(".messages-window").forEach(function (win) {
    new MutationObserver(function () {
      var form = win.querySelector("[data-messages-form]");
      if (!win.classList.contains("is-open") && form && form.hasAttribute("data-changed")) window.location.reload();
    }).observe(win, {attributes: true, attributeFilter: ["class"]});
  });

  // «Вписать …» рядом с «Не хватает данных» в «Сообщениях по заказу»: окно закрывается, курсор — в поле окна заказа на карточке
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-focus-field]");
    if (!btn) return;
    var name = btn.getAttribute("data-focus-field");
    var field = document.querySelector('#ow-main [name="' + name + '"]');
    if (!field) return;
    closeModals();
    field.scrollIntoView({block: "center"});
    field.focus();
  });

  // 14) Каталог: фото позиции не загрузилось — та же заглушка «нет фото», что и без фото, а не значок битой картинки
  function noPhoto(img) {
    var box = document.createElement("div");
    box.className = "thumb"; box.textContent = "нет фото";
    img.replaceWith(box);
  }
  document.addEventListener("error", function (e) {
    if (e.target.matches && e.target.matches("img.thumb")) noPhoto(e.target);
  }, true);                                                              // error does not bubble: caught on the way down
  document.querySelectorAll("img.thumb").forEach(function (img) {
    if (img.complete && !img.naturalWidth && img.getAttribute("src")) noPhoto(img);   // failed before this script ran
  });

  // 15) Шапка таблицы липнет к верху страницы. .table-wrap листает широкую таблицу вбок и потому сам становится
  // контейнером прокрутки: th{position:sticky} липнет к нему, а не к странице. Поэтому шапку внутри обёртки
  // сдвигаем вниз сами, пока таблица проходит под верхним краем (ниже закреплённой панели .stickybar, если она видна).
  // Без скрипта шапка просто не липнет; таблицы без обёртки и .table--plain не трогаем.
  var main = document.querySelector(".main");
  var pageScrolled = new WeakMap();            // обёртка → листает ли её именно страница (а не своя прокрутка внутри)
  function byPage(wrap) {
    if (!pageScrolled.has(wrap)) {
      var ok = getComputedStyle(wrap).maxHeight === "none";          // a wrap with its own height scrolls itself: not ours
      for (var el = wrap.parentElement; el && el !== main; el = el.parentElement) {
        if (/(auto|scroll)/.test(getComputedStyle(el).overflowY)) { ok = false; break; }
      }
      pageScrolled.set(wrap, ok && el === main);
    }
    return pageScrolled.get(wrap);
  }
  var headFrame = 0;
  function placeHeads() {
    headFrame = 0;
    var wraps = main.querySelectorAll(".table-wrap, .table-x");
    if (!wraps.length) return;                                         // no wrapped table on the page: nothing to read
    var line = Math.max(0, main.getBoundingClientRect().top);
    document.querySelectorAll(".stickybar, .main > .topbar").forEach(function (bar) {   // the top bar sticks on a phone (its bottom is above the screen otherwise)
      if (bar.getClientRects().length) line = Math.max(line, bar.getBoundingClientRect().bottom);
    });
    wraps.forEach(function (wrap) {
      var head = wrap.querySelector(":scope > .table:not(.table--plain) > thead");
      if (!head || !byPage(wrap)) return;
      var box = head.parentElement.getBoundingClientRect();              // the table, not the wrap: its scrollbar is not room
      var shift = Math.floor(Math.max(0, Math.min(line - box.top, box.height - head.getBoundingClientRect().height)));
      head.style.transform = shift ? "translateY(" + shift + "px)" : "";
    });
  }
  function headsLater() { if (!headFrame) headFrame = requestAnimationFrame(placeHeads); }
  if (main) {
    window.addEventListener("scroll", headsLater, {passive: true});    // one scroll (2026-11-28): the window moves the page, .main no longer scrolls
    window.addEventListener("resize", function () { pageScrolled = new WeakMap(); headsLater(); });
    document.addEventListener("tires:table-loaded", headsLater);        // the catalog table is swapped in place (may appear only then)
    var barWatch = new MutationObserver(headsLater);                    // a draft bar shown or hidden moves the line and the table
    document.querySelectorAll(".stickybar").forEach(function (bar) { barWatch.observe(bar, {attributes: true, attributeFilter: ["hidden"]}); });
    headsLater();
  }
})();

(function () {
  // A box with data-check-all ticks or unticks the boxes named in it (inside its own form): «Выбрать все» of a table.
  document.addEventListener("change", function (e) {
    var box = e.target;
    if (!box.matches || !box.matches("input[data-check-all]")) return;
    var form = box.closest("form");
    if (!form) return;
    form.querySelectorAll('input[type=checkbox][name="' + box.getAttribute("data-check-all") + '"]').forEach(function (x) { x.checked = box.checked; });
  });
})();

(function () {
  // «Список» of «Заказы» (and every row / card with data-href): a click anywhere on a row opens the order (a link, a button or selected text keeps its own way);
  // «Колонки»: ↑ and ↓ move a column in the form (the order of its fields is the order saved).
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (!t.closest) return;
    var move = t.closest("[data-col-up],[data-col-down]");
    if (move) {
      var li = move.closest("[data-col]");
      var other = move.hasAttribute("data-col-up") ? li.previousElementSibling : li.nextElementSibling;
      if (other) li.parentNode.insertBefore(li, move.hasAttribute("data-col-up") ? other : other.nextElementSibling);
      move.focus();
      return;
    }
    var row = t.closest("[data-href]");                 // every list of orders: a row or a card of an order (the owner 2026-10-29)
    if (!row || t.closest("a,button,input,label,select,.o2-chk") || String(window.getSelection ? window.getSelection() : "")) return;
    if (e.ctrlKey || e.metaKey) window.open(row.getAttribute("data-href"), "_blank");
    else window.location.href = row.getAttribute("data-href");
  });

  // Полоса «Не применено: N» страниц настроек: что изменится в фиде (тот же расчёт, что у страницы черновика) и нужные подтверждения.
  // «Применить» отправляет ровно тот черновик, что описан строкой (rev); без скрипта кнопка работает, подтверждения спросит страница черновика.
  var bar = document.querySelector("[data-settings-bar]");
  function plural(n, one, few, many) {
    var t = Math.abs(n) % 100, u = t % 10;
    return t >= 11 && t <= 14 ? many : u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }
  function refreshPending() {
    fetch(bar.getAttribute("data-pending-url"), { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        var apply = bar.querySelector("[data-pending-apply]");
        if (!d.open) { if (apply) apply.disabled = true; return; }
        var form = bar.querySelector("[data-pending-form]");
        if (form) form.setAttribute("action", "/draft/" + d.draft + "/confirm");
        if (apply) apply.disabled = false;
        bar.querySelector("[data-pending-n]").textContent = d.count;               // the draft the line describes: its own number
        bar.querySelector("[data-pending-title]").textContent = "Не применено: " + d.count + " " + plural(d.count, "правка", "правки", "правок");
        bar.querySelector("[data-pending-line]").textContent = d.line + " Пока вы не нажмёте «Применить», фид не меняется.";
        var rev = bar.querySelector("[data-pending-rev]");
        var changed = rev && rev.value !== d.rev;
        if (rev) rev.value = d.rev;
        if (changed) {                       // another draft than the one agreed to: a tick given for the old one is no consent to this one
          bar.querySelectorAll("[data-pending-checks] input[type=checkbox]").forEach(function (box) { box.checked = false; });
        }
        var checks = bar.querySelector("[data-pending-checks]");
        if (!checks) return;
        var understand = checks.querySelector("[data-check-understand]"), strong = checks.querySelector("[data-check-strong]");
        understand.hidden = !d.guard.over;
        strong.hidden = !d.strong;
        var agreed = bar.querySelector("[data-pending-gone]");
        if (agreed) agreed.value = d.guard.over ? d.guard.gone : "";     // the number the tick is given for: the server checks it is still so
        if (d.guard.over) {
          checks.querySelector("[data-understand-text]").textContent = "Я понимаю: исчезнет " + d.guard.gone + " объявлений (порог защиты " + d.guard.limit + ")";
        }
        checks.hidden = !(d.guard.over || d.strong);
      })
      .catch(function () { bar.querySelector("[data-pending-line]").textContent = "Не удалось посчитать, что изменится: откройте «Подробнее»."; });
  }
  if (bar) {
    window.tiresPending = refreshPending;
    if (!bar.hidden) refreshPending();
  }
  // «Сверка с кабинетом MIM» (окно «Подтверждение» после оформления в WebMIM, владелец 09.11): раз в 5 с, не дольше минуты; номер и
  // сообщения пишет сервер (webmim_cabinet.poll). Закрыли окно: страница обновляется (номер в карточке, журнал).
  // Владелец 10.11: номер уже вписан — сервер отвечает итогом без входа в кабинет; спросить не вышло (r.retry, сеть) — опрос стоит,
  // «Проверить ещё раз» спрашивает один раз (рано: r.retry_in секунд).
  (function () {
    var box = document.querySelector("[data-mim-cabinet]");
    if (!box) return;
    var url = box.getAttribute("data-mim-cabinet"), started = Date.now(), LIMIT = 60000, EVERY = 5000;
    var state = box.querySelector("[data-mim-state]"), fields = box.querySelector("[data-mim-fields]"), lines = box.querySelector("[data-mim-lines]");
    var rub = function (v) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2}) + " ₽"; };
    var put = function (key, text, bad) {
      var dd = box.querySelector('[data-mim="' + key + '"]');
      if (!dd) return;
      dd.textContent = text || "—";
      dd.classList.toggle("text-err", !!bad);
    };
    var show = function (r) {
      if (r.order_number) {
        fields.hidden = false;
        put("order_number", r.order_number); put("invoice", r.invoice || "ещё не выдан"); put("status", r.status);
        put("invoice_date", r.invoice_date); put("transfer", r.transfer);
        if ("sum" in r) { put("sum", rub(r.sum), r.sum_differs); put("purchase", rub(r.purchase), r.sum_differs); }
      }
      (r.lines || []).forEach(function (t) { var li = document.createElement("li"); li.textContent = t; lines.appendChild(li); });
    };
    var retry = box.querySelector("[data-mim-retry]"), manual = false;
    var BUSY = "Кабинет MIM занят или не отвечает. Номер подтянется сам при ежечасной проверке.";
    var stop = function (text) { manual = true; state.textContent = text; if (retry) { retry.hidden = false; retry.disabled = false; } };
    var late = function () { stop("№ счёта ещё не выдан: возьмём позже (почасовое чтение). Окно можно закрыть."); };
    var ask = function () {
      var data = new FormData();
      data.append("csrf", box.getAttribute("data-csrf"));
      fetch(url, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch"}})
        .then(function (r) { if (r.redirected) { window.tiresSignedOut = true; return {signedOut: true}; } if (!r.ok) throw new Error("answer"); return r.json(); })
        .then(function (r) {
          if (r.signedOut) { stop("Вход завершён: обновите страницу и войдите снова."); return; }
          if (manual && !r.final && r.retry_in) { stop("Кабинет MIM только что спрашивали: повторить можно через " + r.retry_in + " с."); return; }
          show(r);
          if (r.final) { state.textContent = r.text; if (retry) retry.hidden = true; return; }
          if (r.retry || manual) { stop(r.text || BUSY); return; }
          if (Date.now() - started > LIMIT) { late(); return; }
          state.textContent = "проверяю… " + (r.text || "");
          setTimeout(ask, EVERY);
        })
        .catch(function () { stop(BUSY); });
    };
    if (retry) retry.addEventListener("click", function () { manual = true; retry.disabled = true; state.textContent = "проверяю…"; ask(); });
    ask();
    var win = box.closest(".modal-backdrop");
    if (win) new MutationObserver(function () { if (!win.classList.contains("is-open")) window.location.replace(window.location.pathname + "#webmim"); })
      .observe(win, {attributes: true, attributeFilter: ["class"]});
  })();
  // Журнал заказа: запись длиннее 4 строк свёрнута, «показать полностью» открывает её (владелец 2026-11-24)
  (function () {
    document.querySelectorAll("[data-clip]").forEach(function (clip) {
      clip.classList.add("is-folded");
      if (clip.scrollHeight <= clip.clientHeight + 1) { clip.classList.remove("is-folded"); return; }
      var more = document.createElement("button");
      more.type = "button";
      more.className = "feed-more";
      more.textContent = "показать полностью";
      more.addEventListener("click", function () {
        var folded = clip.classList.toggle("is-folded");
        more.textContent = folded ? "показать полностью" : "свернуть";
      });
      clip.parentNode.appendChild(more);
    });
  })();
})();

(function () {
  // «Выплаты точкам → Корректировки» (the owner 2026-12-01): the form shows the sum OR the tyres (by «Как считать») and its total at once:
  // the sum × the points checked, or the tyres × each point's rate (data-rate); the server counts it again in the window «было → станет».
  function money(v) { return (Math.round(v * 100) / 100).toLocaleString("ru-RU") + " ₽"; }
  function update(form) {
    var how = form.querySelector("input[name=how]:checked");
    var count = how && how.value === "count";
    var sum = form.querySelector("[data-adjust-sum]"), cnt = form.querySelector("[data-adjust-count]");
    if (sum) sum.hidden = count;
    if (cnt) cnt.hidden = !count;
    var hold = (form.querySelector("input[name=mode]:checked") || {}).value === "hold";
    var boxes = Array.prototype.filter.call(form.querySelectorAll("input[name=points]"), function (b) { return b.checked; });
    var out = form.querySelector("[data-adjust-total]");
    if (!out) return;
    var word = hold ? "Удержать" : "Начислить";
    if (!boxes.length) { out.textContent = "Отметьте точки."; return; }
    if (count) {
      var n = parseInt((form.querySelector("[data-adjust-pieces]") || {}).value, 10);
      if (!(n > 0)) { out.textContent = "Укажите количество шин."; return; }
      var total = 0, parts = [];
      for (var i = 0; i < boxes.length; i++) {
        var rate = parseFloat(boxes[i].getAttribute("data-rate"));
        if (isNaN(rate)) { out.textContent = "Для этой даты ставки за шину нет — укажите сумму."; return; }
        total += rate * n;
        parts.push(money(rate) + " × " + n);
      }
      out.textContent = word + ": " + (boxes.length > 1 ? parts.join(" + ") + " = " : money(total / n) + " × " + n + " шт. = ") + money(total);
    } else {
      var v = parseFloat(String((form.querySelector("[data-adjust-amount]") || {}).value || "").replace(/\s/g, "").replace(",", "."));
      if (!(v > 0)) { out.textContent = "Укажите сумму (без минуса)."; return; }
      out.textContent = word + ": " + money(v) + (boxes.length > 1 ? " × " + boxes.length + " точки = " + money(v * boxes.length) : "");
    }
  }
  function all() { document.querySelectorAll("form[data-adjust-calc]").forEach(update); }
  ["input", "change"].forEach(function (ev) {
    document.addEventListener(ev, function (e) {
      var form = e.target.closest && e.target.closest("form[data-adjust-calc]");
      if (form) update(form);
    });
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all); else all();
})();

// The bell and «Уведомления» open an order on its event (the owner 2026-12-04): ?ev=<record> lights that record of the journal (the tab
// «Все», unfolded, in view), ?focus=<part> opens the part of the card the event is about (the reserve's date, the positions, WebMIM…).
(function () {
  var args = new URLSearchParams(window.location.search), ev = args.get("ev"), focus = args.get("focus");
  if (!ev && !focus) return;
  var PARTS = {reserve: '[name="reserve_until"]', items: "#items", wants: "#wants", webmim: "#webmim", intercity: "#intercity"};
  function light(node) {
    if (!node) return null;
    for (var p = node.parentElement; p; p = p.parentElement) { if (p.tagName === "DETAILS") p.open = true; if (p.hidden) p.hidden = false; }
    node.classList.add("is-target");
    return node;
  }
  function go() {
    var first = null;
    if (focus && PARTS[focus]) {
      var part = document.querySelector(PARTS[focus]);
      if (part && part.tagName === "DETAILS") part.open = true;
      first = light(part && part.tagName === "INPUT" ? (part.closest("label") || part) : part);
    }
    if (ev && /^\d+$/.test(ev)) {
      var mark = document.getElementById("ev-" + ev), li = mark && mark.closest("li");   // the record's anchor (order_card.html)
      if (li) {
        var all = document.querySelector('[data-feed-tab=""]');
        if (all) all.click();
        var clip = li.querySelector("[data-clip]");
        if (clip && clip.classList.contains("is-folded")) { var more = li.querySelector(".feed-more"); if (more) more.click(); }
        light(li);
        if (!first) first = li;
        else li.scrollIntoView({block: "nearest"});
      }
    }
    if (first) first.scrollIntoView({block: "center"});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { setTimeout(go, 0); });
  else setTimeout(go, 0);
})();

(function () {
  // «bulk» (the owner 2026-12-16: «Задачи», «Уведомления»; templates/_bulk.html): the ticks of the rows tied to a form[data-bulk-bar] by
  // `form=`; «Выбрать все» ticks the rows of the page, «Выбрано: N», «Снять выбор»; the buttons show once something is ticked (or «ко всем
  // по фильтру»). A button with data-bulk-confirm asks in the panel's window (5b) with the number; another button sends without asking.
  document.querySelectorAll("form[data-bulk-bar]").forEach(function (form) {
    var id = form.id, acts = form.querySelector("[data-bulk-acts]"), all = form.querySelector("[data-bulk-all]");
    var count = form.querySelector("[data-bulk-count]"), scope = form.querySelector("[data-bulk-scope]");
    function rows() { return document.querySelectorAll('input[data-bulk-row][form="' + id + '"]'); }
    function picked() {
      if (scope && scope.checked) return Number(form.getAttribute("data-bulk-total")) || 0;
      var n = 0;
      rows().forEach(function (b) { if (b.checked) n += 1; });
      return n;
    }
    function sync() {
      var n = picked(), boxes = rows(), ticked = 0;
      boxes.forEach(function (b) {
        if (b.checked) ticked += 1;
        var row = b.closest("tr, article");
        if (row) row.classList.toggle("is-selected", b.checked);
      });
      if (count) count.textContent = n;
      if (acts) acts.hidden = n === 0;
      if (all) { all.checked = ticked > 0 && ticked === boxes.length; all.indeterminate = ticked > 0 && ticked < boxes.length; }
    }
    document.addEventListener("change", function (e) {
      var t = e.target;
      if (t === all) rows().forEach(function (b) { b.checked = all.checked; });
      if (t === all || t === scope || (t.matches && t.matches("input[data-bulk-row]") && t.getAttribute("form") === id)) sync();
    });
    var clear = form.querySelector("[data-bulk-clear]");
    if (clear) clear.addEventListener("click", function () {
      rows().forEach(function (b) { b.checked = false; });
      if (scope) scope.checked = false;
      sync();
    });
    form.addEventListener("click", function (e) {             // before the submit (5b listens to it): the window only for its own button
      var b = e.target.closest && e.target.closest("button[name=how]");
      if (!b) return;
      var ask = b.getAttribute("data-bulk-confirm");
      if (ask) {
        form.setAttribute("data-confirm", ask.replace("{n}", String(picked())));
        form.setAttribute("data-confirm-title", "Подтвердите действие");
        form.setAttribute("data-confirm-ok", b.getAttribute("data-bulk-confirm-ok") || b.textContent);
        form.setAttribute("data-confirm-danger", "");
      } else {
        ["data-confirm", "data-confirm-title", "data-confirm-ok", "data-confirm-danger"].forEach(function (a) { form.removeAttribute(a); });
      }
    });
    sync();
  });

  // «Вы изменили данные после проверки» (common.changed_after_check, 2026-12-25): the window «было → станет» with the warning is brought
  // into view; the page itself keeps its place.
  (function () {
    var reseen = document.querySelector("[data-reseen]");
    if (reseen && reseen.scrollIntoView) reseen.scrollIntoView({block: "nearest"});
  })();

  // 13g) После действия — та же вкладка-якорь (#tab-…, #levels): браузер не шлёт якорь серверу, поэтому ответ формы (panel/stay.py
  //      возвращает вкладку, фильтры и страницу списка) приходит без него. Форма отправлена со страницы с якорем — та же страница
  //      открывается с ним снова (без прокрутки: место держит 13d); вкладки, что слушают hashchange, переключаются.
  (function () {
    var KEY = "post-hash", mark = null;
    try { mark = JSON.parse(sessionStorage.getItem(KEY) || "null"); sessionStorage.removeItem(KEY); } catch (e) { mark = null; }
    function keep(form) {
      if (!window.location.hash || (form && form.hasAttribute && form.hasAttribute("data-ajax"))) return;
      try { sessionStorage.setItem(KEY, JSON.stringify({path: window.location.pathname, hash: window.location.hash, at: Date.now()})); } catch (e) { /* private mode */ }
    }
    window.addEventListener("submit", function (e) { if (!e.defaultPrevented) keep(e.target); });
    document.addEventListener("change", function (e) { var f = e.target.closest && e.target.closest("form[data-autosubmit]"); if (f && (f.method || "").toLowerCase() === "post") keep(f); }, true);
    var nav = window.performance && performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
    if (!mark || typeof mark.hash !== "string" || mark.path !== window.location.pathname || window.location.hash) return;
    if ((nav && nav.type !== "navigate") || Date.now() - (mark.at || 0) > 60000) return;
    if (!/^#[\w-]{1,80}$/.test(mark.hash) || !document.getElementById(mark.hash.slice(1))) return;
    history.replaceState(history.state, "", window.location.pathname + window.location.search + mark.hash);
    try { window.dispatchEvent(new HashChangeEvent("hashchange")); } catch (e) { /* an old browser: the tab by its default */ }
  })();
})();
