/* «Аналитика рекламы» (2026-12-07): «Фильтры», описание «Показать полностью», «Таблица» у графиков, тёмная тема (общая с Дашбордом),
   графики Chart.js 4.4.1 (static/vendor) по данным страницы (#ads-data). Нет Chart.js — у карточек остаются таблицы. Только просмотр. */
(function () {
  "use strict";
  var root = document.querySelector("[data-ads]");
  if (!root) return;
  var store = {
    get: function (k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* no storage */ } }
  };
  var css = function (name) { return getComputedStyle(root).getPropertyValue(name).trim(); };
  var fmt = function (n) { return Math.round(n).toLocaleString("ru-RU"); };
  var rub = function (n) { return (n < 0 ? "−" : "") + fmt(Math.abs(n)) + " ₽"; };

  // ---- «Фильтры» ----
  var toggle = root.querySelector("[data-ads-filters-toggle]");
  if (toggle) toggle.addEventListener("click", function () {
    var open = toggle.closest("form").classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  });

  // ---- the description: two lines, then all ----
  var about = root.querySelector("[data-ads-about]"), aboutBtn = root.querySelector("[data-ads-about-toggle]");
  if (about && aboutBtn) aboutBtn.addEventListener("click", function () {
    var open = about.classList.toggle("is-open");
    aboutBtn.textContent = open ? "Скрыть" : "Показать полностью";
    aboutBtn.setAttribute("aria-expanded", open ? "true" : "false");
  });

  // ---- «Таблица» ----
  root.querySelectorAll("[data-ads-table]").forEach(function (b) {
    b.addEventListener("click", function () {
      var on = b.closest(".dash-card").classList.toggle("show-table");
      b.textContent = on ? "График" : "Таблица";
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  });

  // ---- the charts ----
  var src = document.getElementById("ads-data"), data = null;
  try { data = src ? JSON.parse(src.getAttribute("data-json")) : null; } catch (e) { data = null; }
  var charts = [];
  var step = store.get("ads-step") === "week" ? "week" : "day";

  var weeks = function (days) {
    var out = [], cur = null;
    days.forEach(function (d) {
      var dt = new Date(d.day + "T00:00:00"), monday = new Date(dt);
      monday.setDate(dt.getDate() - ((dt.getDay() + 6) % 7));
      var key = monday.toISOString().slice(0, 10);
      if (!cur || cur.key !== key) { cur = { key: key, day: d.day, spend: 0, pieces: 0 }; out.push(cur); }
      cur.spend += d.spend; cur.pieces += d.pieces;
    });
    return out;
  };
  var label = function (iso) { return iso.slice(8, 10) + "." + iso.slice(5, 7); };

  var draw = function () {
    charts.forEach(function (c) { c.destroy(); });
    charts = [];
    if (!window.Chart || !data) {                               // no library: the cards show their tables
      root.querySelectorAll(".dash-card").forEach(function (c) { if (c.querySelector("canvas")) c.classList.add("show-table"); });
      return;
    }
    var grid = css("--d-grid"), text = css("--d-text-2"), s1 = css("--d-s1"), s2 = css("--d-s2");
    var axis = { grid: { color: grid }, ticks: { color: text } };
    var trend = document.getElementById("ads-trend");
    if (trend) {
      var rows = step === "week" ? weeks(data.series) : data.series;
      charts.push(new window.Chart(trend, {
        data: {
          labels: rows.map(function (r) { return step === "week" ? "с " + label(r.day) : label(r.day); }),
          datasets: [
            { type: "bar", label: "Расход", data: rows.map(function (r) { return r.spend; }), backgroundColor: s1, yAxisID: "y", order: 2 },
            { type: "line", label: "Продано шин", data: rows.map(function (r) { return r.pieces; }), borderColor: s2, backgroundColor: s2,
              yAxisID: "y1", tension: 0.25, pointRadius: 3, order: 1 }
          ]
        },
        options: {
          maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
          plugins: { legend: { labels: { color: text } }, tooltip: { callbacks: { label: function (c) {
            return c.dataset.label + ": " + (c.datasetIndex === 0 ? rub(c.parsed.y) : c.parsed.y + " шт.");
          } } } },
          scales: { x: axis, y: { grid: { color: grid }, ticks: { color: text, callback: function (v) { return fmt(v); } }, beginAtZero: true },
                    y1: { position: "right", grid: { drawOnChartArea: false }, ticks: { color: text, precision: 0 }, beginAtZero: true } }
        }
      }));
    }
    var brands = document.getElementById("ads-brands");
    if (brands && data.brands.length) {
      charts.push(new window.Chart(brands, {
        type: "bar",
        data: {
          labels: data.brands.map(function (b) { return b.name; }),
          datasets: [
            { label: "Расход", data: data.brands.map(function (b) { return b.spend; }), backgroundColor: s1 },
            { label: "Прибыль после рекламы", data: data.brands.map(function (b) { return b.profit; }), backgroundColor: s2 }
          ].filter(function (ds, i) { return i === 0 || data.brands.some(function (b) { return b.profit !== undefined; }); })
        },
        options: {
          indexAxis: "y", maintainAspectRatio: false,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return c.dataset.label + ": " + rub(c.parsed.x); },
            afterBody: function (items) { var b = data.brands[items[0].dataIndex]; return "Продано шин: " + b.pieces; } } } },
          scales: { x: { grid: { color: grid }, ticks: { color: text, callback: function (v) { return fmt(v); } } }, y: { grid: { display: false }, ticks: { color: text } } }
        }
      }));
    }
  };

  var seg = root.querySelector("[data-ads-step]");
  var markStep = function () {
    if (!seg) return;
    seg.querySelectorAll("button").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-s") === step); });
  };
  if (seg) seg.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-s]");
    if (!b) return;
    step = b.getAttribute("data-s");
    store.set("ads-step", step);
    markStep();
    draw();
  });
  markStep();

  // ---- the theme (the same choice as «Дашборд») ----
  var themeBtn = root.querySelector("[data-ads-theme]");
  var applyTheme = function (dark) {
    if (dark) root.setAttribute("data-theme", "dark"); else root.removeAttribute("data-theme");
    if (themeBtn) {
      themeBtn.textContent = dark ? "Светлая тема" : "Тёмная тема";
      themeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
    }
  };
  applyTheme(store.get("dash-theme") === "dark");
  if (themeBtn) themeBtn.addEventListener("click", function () {
    var dark = root.getAttribute("data-theme") !== "dark";
    store.set("dash-theme", dark ? "dark" : "light");
    applyTheme(dark);
    draw();
  });

  if (window.Chart) draw(); else window.addEventListener("load", draw);
})();
