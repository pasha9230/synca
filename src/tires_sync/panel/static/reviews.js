/* «Отзывы» (reviews.html, 2026-12-03): a long review folds to three lines with «ещё»; a template chosen in «Ответить» puts its text into the
   field (a text typed by hand is kept unless it is the template chosen before). Without this script: the full text, the server takes the
   template when the field is empty — as before. */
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
