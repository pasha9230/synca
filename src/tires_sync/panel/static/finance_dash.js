/* «Аналитика → Дашборд»: графики по данным страницы (#dash-data, JSON из finance_dash_charts.build). Chart.js 4.4.1 лежит у нас
   (static/vendor), внешних запросов нет. Нет Chart.js — карточки показывают таблицы. Только просмотр: ничего не отправляет. */
(function () {
  "use strict";
  var root = document.querySelector("[data-dash]");
  var more = root && root.querySelector("[data-kpis-more]");        // на телефоне: «ещё N показателей» раскрывает остальные карточки
  if (more) {
    var label = more.textContent;
    more.addEventListener("click", function () {
      var open = more.parentNode.classList.toggle("is-open");
      more.setAttribute("aria-expanded", open ? "true" : "false");
      more.textContent = open ? "свернуть ▴" : label;
    });
  }
  var src = document.getElementById("dash-data");
  if (!root || !src) return;
  var data;
  try { data = JSON.parse(src.getAttribute("data-json")); } catch (e) { return; }

  var fmt = function (n) { return Math.round(n).toLocaleString("ru-RU"); };
  var rub = function (n) { return (n < 0 ? "−" : "") + fmt(Math.abs(n)) + " ₽"; };
  var short = function (n) {
    if (n < 0) return "−" + short(-n);
    if (n >= 1e6) return (n / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " млн";
    if (n >= 1e3) return Math.round(n / 1e3) + " тыс";
    return fmt(n);
  };
  var css = function (name) { return getComputedStyle(root).getPropertyValue(name).trim(); };
  var store = {
    get: function (k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* no storage: the choice lives till the reload */ } }
  };

  // ---- «Что сделать»: «Скрыть на неделю» — только у этого человека в этом браузере (localStorage), через 7 дней строка вернётся ----
  (function () {
    var box = root.querySelector("[data-dash-todo]");
    if (!box) return;
    var KEY = "dash-todo-hidden", WEEK = 7 * 864e5;
    var read = function () { try { return JSON.parse(store.get(KEY) || "{}") || {}; } catch (e) { return {}; } };
    var apply = function () {
      var hidden = read(), now = Date.now(), n = 0;
      box.querySelectorAll("[data-signal]").forEach(function (row) {
        var until = hidden[row.getAttribute("data-signal")];
        var off = until && until > now;
        row.hidden = !!off;
        if (off) n++;
      });
      var count = box.querySelector("[data-todo-count]"), all = box.querySelectorAll("[data-signal]").length;
      if (count) count.textContent = all - n;
      var none = box.querySelector("[data-todo-none]");
      if (none) none.hidden = !(all && n === all);
      var note = box.querySelector("[data-todo-hidden]");
      if (note) { note.hidden = !n; note.querySelector("[data-todo-hidden-n]").textContent = n; }
    };
    box.querySelectorAll("[data-todo-hide]").forEach(function (b) {
      b.hidden = false;
      b.addEventListener("click", function () {
        var hidden = read(), now = Date.now();
        Object.keys(hidden).forEach(function (k) { if (hidden[k] <= now) delete hidden[k]; });
        hidden[b.getAttribute("data-todo-hide")] = now + WEEK;
        store.set(KEY, JSON.stringify(hidden));
        apply();
      });
    });
    var show = box.querySelector("[data-todo-show]");
    if (show) show.addEventListener("click", function () { store.set(KEY, "{}"); apply(); });
    apply();
  })();

  // ---- «Таблица» ----
  root.querySelectorAll("[data-dash-table]").forEach(function (b) {
    b.addEventListener("click", function () {
      var card = b.closest(".dash-card");
      var on = card.classList.toggle("show-table");
      b.textContent = on ? "График" : "Таблица";
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  });

  // ---- the filters: a choice shows at once ----
  var form = root.querySelector("[data-dash-filters]");
  if (form) {
    form.querySelectorAll("select").forEach(function (s) {
      s.addEventListener("change", function () {
        if (s.name === "p" && s.value === "custom") return;          // the days of «Свой» first
        form.submit();
      });
    });
  }

  // ---- the theme of the dashboard ----
  var themeBtn = root.querySelector("[data-dash-theme]");
  var applyTheme = function (dark) {
    if (dark) root.setAttribute("data-theme", "dark"); else root.removeAttribute("data-theme");
    if (themeBtn) {
      themeBtn.textContent = dark ? "Светлая тема" : "Тёмная тема";
      themeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
    }
  };
  applyTheme(store.get("dash-theme") === "dark");

  // ---- sparklines (SVG, no library) ----
  var sparks = function () {
    var color = css("--d-s1"), card = css("--d-card");
    root.querySelectorAll("svg[data-spark]").forEach(function (svg) {
      var k = data.kpis[+svg.getAttribute("data-spark")];
      var vals = (k && k.spark || []).map(function (v) { return v === null || v === undefined ? null : +v; });
      var known = vals.filter(function (v) { return v !== null; });
      if (known.length < 2) { svg.innerHTML = ""; return; }
      var w = 200, h = 34, p = 3, mn = Math.min.apply(null, known), mx = Math.max.apply(null, known);
      var step = (w - 2 * p) / (vals.length - 1);
      var d = "", last = null;
      vals.forEach(function (v, i) {
        if (v === null) return;
        var x = p + i * step, y = h - p - (mx === mn ? 0.5 : (v - mn) / (mx - mn)) * (h - 2 * p);
        d += (last ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1) + " ";
        last = [x, y];
      });
      svg.innerHTML = '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>' +
        '<circle cx="' + last[0] + '" cy="' + last[1] + '" r="3" fill="' + color + '" stroke="' + card + '" stroke-width="2"/>';
      var title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = "По неделям: " + (data.spark_weeks || []).map(function (wk, i) {
        return wk + " — " + (vals[i] === null ? "—" : (k.kind === "money" ? rub(vals[i]) : (k.kind === "pct" ? vals[i].toLocaleString("ru-RU") + " %" : vals[i].toLocaleString("ru-RU"))));
      }).join("; ");
      svg.appendChild(title);
    });
  };

  // ---- the charts ----
  var charts = [];
  var trendCard = root.querySelector('[data-chart-card="trend"]');
  var step = (data.trend && data.trend.step) || "day";
  var stored = store.get("dash-step");
  if (stored === "day" || stored === "week") step = stored;
  if (data.trend && data.trend.days.length > 92) step = "week";      // a long period: the days would be unreadable

  var base = function () {
    return {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { backgroundColor: css("--d-card"), titleColor: css("--d-text"), bodyColor: css("--d-text"), borderColor: css("--d-line"),
                   borderWidth: 1, padding: 8, boxPadding: 4, usePointStyle: true }
      },
      scales: {
        x: { grid: { display: false }, border: { color: css("--d-line") }, ticks: { color: css("--d-text-2"), font: { size: 11 }, maxRotation: 0, autoSkipPadding: 12 } },
        y: { grid: { color: css("--d-grid") }, border: { display: false }, ticks: { color: css("--d-text-2"), font: { size: 11 }, callback: function (v) { return short(v); } } }
      }
    };
  };
  var canvas = function (id) { return document.getElementById(id); };

  var build = function () {
    sparks();
    if (trendCard) {
      trendCard.setAttribute("data-step", step);
      trendCard.querySelectorAll("[data-dash-step] button").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-s") === step); });
    }
    if (!window.Chart) {                                                // no library: the tables instead
      root.querySelectorAll(".dash-card").forEach(function (c) { if (c.querySelector("canvas")) c.classList.add("show-table"); });
      return;
    }
    charts.splice(0).forEach(function (c) { c.destroy(); });
    var s1 = css("--d-s1"), s2 = css("--d-s2"), s3 = css("--d-s3"), s1s = css("--d-s1-soft"), other = css("--d-other"), card = css("--d-card");
    var series = [s1, s2, s3, css("--d-q6"), css("--d-q3"), other];
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    if (canvas("dash-trend")) {
      var rows = step === "day" ? data.trend.days : data.trend.weeks;
      var o = base();
      o.plugins.tooltip.callbacks = { label: function (c) { return " " + c.dataset.label + ": " + rub(c.parsed.y); } };
      var isDay = step === "day";
      charts.push(new Chart(canvas("dash-trend"), {
        type: isDay ? "line" : "bar",
        data: { labels: rows.map(function (r) { return r.label; }), datasets: [
          { label: "Оборот", data: rows.map(function (r) { return r.revenue; }), borderColor: s1, backgroundColor: s1, borderWidth: 2, pointRadius: 0,
            pointHoverRadius: 5, pointHoverBorderColor: card, pointHoverBorderWidth: 2, tension: 0.15, borderRadius: 4, borderSkipped: "start",
            barPercentage: 0.8, categoryPercentage: 0.7 },
          { label: "Наценка", data: rows.map(function (r) { return r.profit; }), borderColor: s2, backgroundColor: s2, borderWidth: 2, pointRadius: 0,
            pointHoverRadius: 5, pointHoverBorderColor: card, pointHoverBorderWidth: 2, tension: 0.25, borderRadius: 4, borderSkipped: "start",
            barPercentage: 0.8, categoryPercentage: 0.7 },
          { label: "Оборот, прошлый период", data: rows.map(function (r) { return r.prev_revenue; }), type: "line", borderColor: s1s,
            backgroundColor: s1s, borderDash: [5, 4], borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.25 }
        ].filter(function (ds, i) { return i === 0 || (i === 1 ? rows.some(function (r) { return r.profit !== undefined; }) : data.trend.prev !== false); }) }, options: o }));
    }

    if (canvas("dash-accounts")) {
      var acc = data.accounts;
      root.querySelectorAll(".dash-shares i[data-color]").forEach(function (i) { i.style.background = series[+i.getAttribute("data-color") % series.length]; });
      var ob = base();
      charts.push(new Chart(canvas("dash-accounts"), { type: "doughnut",
        data: { labels: acc.map(function (a) { return a.name; }), datasets: [{ data: acc.map(function (a) { return Math.max(a.revenue, 0); }),
          backgroundColor: acc.map(function (a, i) { return series[i % series.length]; }), borderColor: card, borderWidth: 2, hoverOffset: 4 }] },
        options: { responsive: true, maintainAspectRatio: false, animation: false, cutout: "68%", plugins: { legend: { display: false },
          tooltip: Object.assign({}, ob.plugins.tooltip, { callbacks: { label: function (c) {
            var a = acc[c.dataIndex]; return " " + a.name + ": " + rub(a.revenue) + (a.share !== null ? " (" + a.share.toLocaleString("ru-RU") + " %)" : "");
          } } }) } } }));
    }

    var hbar = function (id, rows, label, colors, tick, tip) {
      if (!canvas(id)) return;
      var oh = base();
      oh.indexAxis = "y";
      oh.interaction = { mode: "nearest", axis: "y", intersect: false };
      oh.scales.x.grid = { color: css("--d-grid") };
      oh.scales.x.ticks.callback = function (v) { return v; };
      oh.scales.y.grid = { display: false };
      oh.scales.y.ticks.callback = tick;
      oh.plugins.tooltip.callbacks = { label: tip };
      charts.push(new Chart(canvas(id), { type: "bar",
        data: { labels: rows.map(function (r) { return r.name; }), datasets: [{ label: label, data: rows.map(function (r) { return r.pieces; }),
          backgroundColor: colors, borderRadius: { topRight: 4, bottomRight: 4 }, borderSkipped: "start", barPercentage: 0.75, categoryPercentage: 0.9 }] },
        options: oh }));
    };
    hbar("dash-sizes", data.sizes, "Продано", s1, function (v) { return this.getLabelForValue(v); },
         function (c) { var r = data.sizes[c.dataIndex]; return [" Продано: " + r.pieces + " шт", " Оборот: " + rub(r.revenue)]; });
    hbar("dash-brands", data.brands, "Продано", data.brands.map(function (b) { return b.other ? other : s1; }),
         function (v) { var b = data.brands[v]; return b.name + (b.profit_per_tyre != null ? " · " + fmt(b.profit_per_tyre) + " ₽/шт" : ""); },
         function (c) { var b = data.brands[c.dataIndex]; return [" Продано: " + b.pieces + " шт"].concat(b.profit_per_tyre === undefined ? [] : [" Наценка на шину: " + (b.profit_per_tyre !== null ? rub(b.profit_per_tyre) : "—")]); });

    if (canvas("dash-seasons")) {
      var os = base();
      os.scales.x.stacked = true; os.scales.y.stacked = true; os.scales.y.ticks.callback = function (v) { return v; };
      os.plugins.tooltip.callbacks = { label: function (c) { return " " + c.dataset.label + ": " + c.parsed.y + " шт"; } };
      var sets = [["Зима", s1], ["Лето", s2], ["Всесезон", s3], ["не указан", other]].filter(function (p) {
        return p[0] !== "не указан" || data.seasons.some(function (w) { return w[p[0]]; });
      });
      charts.push(new Chart(canvas("dash-seasons"), { type: "bar",
        data: { labels: data.seasons.map(function (w) { return w.label; }), datasets: sets.map(function (p) {
          return { label: p[0], data: data.seasons.map(function (w) { return w[p[0]]; }), backgroundColor: p[1], borderColor: card,
                   borderWidth: { top: 1 }, borderSkipped: false, barPercentage: 0.7, categoryPercentage: 0.8 };
        }) }, options: os }));
    }

    if (canvas("dash-cash") && data.cash) {
      var oc = base();
      oc.plugins.tooltip.callbacks = { label: function (c) { return " " + c.dataset.label + ": " + rub(Math.abs(c.parsed.y)); } };
      var wk = data.cash.weeks;
      charts.push(new Chart(canvas("dash-cash"), { type: "bar",
        data: { labels: wk.map(function (w) { return w.label; }), datasets: [
          { label: "Пришло", data: wk.map(function (w) { return w["in"]; }), backgroundColor: s1, borderRadius: 4, borderSkipped: "start",
            barPercentage: 0.8, categoryPercentage: 0.7, order: 2 },
          { label: "Ушло", data: wk.map(function (w) { return -w.out; }), backgroundColor: s2, borderRadius: 4, borderSkipped: "start",
            barPercentage: 0.8, categoryPercentage: 0.7, order: 2 },
          { label: "Остаток", data: wk.map(function (w) { return w.balance; }), type: "line", borderColor: css("--d-text-2"),
            backgroundColor: css("--d-text-2"), borderWidth: 2, pointRadius: 4, pointBorderColor: card, pointBorderWidth: 2, order: 1 }
        ] }, options: oc }));
    }

    if (canvas("dash-waterfall")) {
      var steps = data.waterfall, run = 0;
      var bars = steps.map(function (s) {
        if (s.total) { run = s.amount; return [0, s.amount]; }
        var a = run; run += s.amount; return [Math.min(a, run), Math.max(a, run)];
      });
      var ow = base();
      ow.interaction = { mode: "nearest", axis: "x", intersect: false };
      ow.scales.x.ticks.autoSkip = false;                               // every article named
      ow.scales.x.ticks.callback = function (v) { var n = this.getLabelForValue(v); return n.length > 14 ? n.slice(0, 13) + "…" : n; };
      ow.plugins.tooltip.callbacks = { label: function (c) { var s = steps[c.dataIndex]; return " " + (s.total ? "" : (s.amount < 0 ? "− " : "+ ")) + rub(Math.abs(s.amount)); } };
      charts.push(new Chart(canvas("dash-waterfall"), { type: "bar",
        data: { labels: steps.map(function (s) { return s.name; }), datasets: [{ data: bars,
          backgroundColor: steps.map(function (s, i) { return s.total ? (i === 0 ? s1 : (s.amount < 0 ? css("--d-bad") : s3)) : (s.amount < 0 ? s2 : s3); }),
          borderRadius: 4, borderSkipped: false, barPercentage: 0.75 }] }, options: ow }));
    }
  };

  if (trendCard) {
    trendCard.querySelectorAll("[data-dash-step] button").forEach(function (b) {
      b.addEventListener("click", function () { step = b.getAttribute("data-s"); store.set("dash-step", step); build(); });
    });
  }
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var dark = root.getAttribute("data-theme") !== "dark";
      applyTheme(dark);
      store.set("dash-theme", dark ? "dark" : "light");
      build();
    });
  }
  build();
})();
