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

  /* «Настройки → Аккаунты Авито» (2026-12-04): a tick saves itself — only its row goes to /reviews/accounts (the other accounts are
     never rewritten from this page), the row's ticks wait while it is sent, then show what was saved; «Сохранено» (or «Не сохранено»
     and the tick goes back). «Сохранить всё» is then hidden. «всем»/«никому» of a column post the form. */
  var flagsForm = document.querySelector("form[data-flags-form]");
  if (flagsForm && window.fetch && window.FormData) {
    var saveAll = flagsForm.querySelector("[data-save-all]"), note = flagsForm.querySelector("[data-autosave-note]");
    if (saveAll) saveAll.hidden = true;
    if (note) note.hidden = false;
    document.addEventListener("change", function (e) {
      var box = e.target;
      if (!box || !box.hasAttribute || !box.hasAttribute("data-flag")) return;
      var row = box.closest("tr"), out = row && row.querySelector("[data-saved]");
      if (!row) return;
      var id = row.getAttribute("data-flags"), boxes = row.querySelectorAll("input[data-flag]"), body = new FormData();
      var csrf = flagsForm.querySelector("input[name=csrf]");
      body.append("csrf", csrf ? csrf.value : "");
      body.append("ids", id);
      boxes.forEach(function (b) { if (b.checked) body.append(b.name, "1"); b.disabled = true; });
      if (out) out.textContent = "Сохраняю…";
      fetch(flagsForm.action, {method: "POST", body: body, credentials: "same-origin",
                               headers: {"X-Requested-With": "fetch", "Accept": "application/json"}})
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (data) {
          var saved = (data.flags || {})[id], w = row.querySelector("[data-ask-needs-load]");
          if (!saved) throw new Error("no row");
          boxes.forEach(function (b) { var key = b.name.split("-")[0]; if (key in saved) b.checked = !!saved[key]; });
          if (w) w.hidden = (data.needs_load || []).map(String).indexOf(id) < 0;
          if (out) out.textContent = "Сохранено ✓";
        })
        .catch(function () {
          box.checked = !box.checked;
          if (out) out.textContent = "Не сохранено — обновите страницу";
        })
        .then(function () { boxes.forEach(function (b) { b.disabled = false; }); });
    });
  }
})();
