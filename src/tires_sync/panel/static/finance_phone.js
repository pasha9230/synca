// «Деньги и отчёты» на телефоне (владелец 2026-12-26, макет 2). Подключён сразу после вкладок (_finance_tabs, _payouts_tabs), до отрисовки:
// открытая вкладка в ряду видна без прокрутки, заголовок «Финансы» называется как пункт меню. На компьютере ничего не делает.
(function () {
  "use strict";
  if (!window.matchMedia || !window.matchMedia("(max-width:760px)").matches) return;
  var on = null;
  document.querySelectorAll("[data-finance-tabs],[data-money-tabs],[data-payouts-tabs]").forEach(function (row) {
    var tab = row.querySelector(".is-active");
    if (!tab) return;
    on = tab;
    row.scrollLeft += tab.getBoundingClientRect().left - row.getBoundingClientRect().left - (row.clientWidth - tab.offsetWidth) / 2;
  });
  var name = document.querySelector(".page-head h1");
  name = name && name.firstChild;                      // the text only: the «?» beside it stays
  if (on && name && name.nodeType === 3 && name.nodeValue.trim() === "Финансы") name.nodeValue = on.textContent.trim();
})();
