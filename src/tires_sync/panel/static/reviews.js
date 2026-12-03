/* «Отзывы» (reviews.html, 2026-12-03): a long review folds to two lines with «ещё»; a template chosen in «Ответить» puts its text into the
   field (a text typed by hand is kept unless it is the template chosen before); the ticks of a list are counted («Отмечено: N») and
   «отметить все» ticks the page. Without this script: the full text, the server takes the template when the field is empty, the ticks work. */
(function () {
  document.querySelectorAll(".rv-text.is-long").forEach(function (box) {
    box.classList.add("is-clipped");
    if (box.scrollHeight <= box.clientHeight + 2) { box.classList.remove("is-clipped"); return; }
    var more = document.createElement("button");
    more.type = "button";
    more.className = "rv-more";
    more.textContent = "ещё";
    more.addEventListener("click", function () {
      var folded = box.classList.toggle("is-clipped");
      more.textContent = folded ? "ещё" : "свернуть";
    });
    box.insertAdjacentElement("afterend", more);
  });

  function ticks(formId) {
    return document.querySelectorAll('input[type=checkbox][form="' + formId + '"]');
  }
  function count(formId) {
    var n = 0;
    ticks(formId).forEach(function (box) { if (box.checked) n += 1; });
    var bar = document.querySelector('[data-bulk="' + formId + '"]'), out = bar && bar.querySelector("[data-picked]");
    if (out) out.textContent = n;
    if (bar) bar.classList.toggle("is-picked", n > 0);
  }
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (!t || t.type !== "checkbox") return;
    var all = t.getAttribute("data-pick-all");
    if (all) {
      ticks(all).forEach(function (box) { box.checked = t.checked; });
      count(all);
      return;
    }
    var formId = t.getAttribute("form");
    if (formId && (formId.indexOf("bulk-") === 0 || formId === "ask-pick")) count(formId);
  });

  document.addEventListener("change", function (e) {
    var pick = e.target.closest && e.target.closest("select[data-review-template]");
    if (!pick) return;
    var area = pick.form && pick.form.querySelector("textarea[name=text]");
    if (!area) return;
    var opt = pick.options[pick.selectedIndex], body = opt ? opt.getAttribute("data-body") || "" : "";
    if (!area.value.trim() || area.value === area.getAttribute("data-from-template")) {
      area.value = body;
      area.setAttribute("data-from-template", body);
    }
    area.focus();
  });
})();
