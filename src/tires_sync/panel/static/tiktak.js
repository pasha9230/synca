/* «Тик-Так» (routes_tiktak): the constructor shows only the parts of the chosen event and of each chosen action, the empty action slots
   after the first open with «+ Действие»; the list switches an automation on/off at once. Without the script every part is shown and the
   buttons of the forms work as they are (the server reads only what the choice needs). */
(function () {
  function fit(scope, value) {
    scope.querySelectorAll("[data-for]").forEach(function (el) {
      var owner = el.parentElement && el.parentElement.closest("[data-action], [data-tiktak-form]");
      if (owner !== scope) return;                             // the parts of another action slot are its own
      el.hidden = el.getAttribute("data-for").split(" ").indexOf(value) < 0;
    });
  }

  function newTemplate(slot) {
    var pick = slot.querySelector("[data-template]"), box = slot.querySelector("[data-new-template]");
    if (pick && box) box.hidden = pick.value !== "new";
  }

  var form = document.querySelector("[data-tiktak-form]");
  if (form) {
    var trig = form.querySelector("[data-trigger]");
    if (trig) {
      fit(form, trig.value);
      trig.addEventListener("change", function () { fit(form, trig.value); });
    }
    var slots = form.querySelectorAll("[data-action]");
    slots.forEach(function (slot) {
      var kind = slot.querySelector("[data-action-kind]");
      fit(slot, kind.value);
      newTemplate(slot);
      kind.addEventListener("change", function () { fit(slot, kind.value); });
      slot.addEventListener("change", function (e) { if (e.target.matches("[data-template]")) newTemplate(slot); });
    });
    var empty = form.querySelectorAll("[data-action][data-empty]");
    if (empty.length && !form.querySelector("[data-action-kind][disabled]")) {
      empty.forEach(function (slot) { slot.hidden = true; });
      var more = document.createElement("button");
      more.type = "button";
      more.className = "btn btn--secondary btn--sm";
      more.textContent = "+ Действие";
      empty[empty.length - 1].after(more);
      more.addEventListener("click", function () {
        var next = form.querySelector("[data-action][data-empty][hidden]");
        if (next) next.hidden = false;
        if (!form.querySelector("[data-action][data-empty][hidden]")) more.remove();
      });
    }
  }

  document.addEventListener("submit", function (e) {
    var sw = e.target.closest("[data-tiktak-switch]");
    if (!sw || !window.fetch) return;
    e.preventDefault();
    var input = sw.querySelector("input[name=on]"), btn = sw.querySelector("button"), card = sw.closest("[data-tiktak]");
    btn.disabled = true;
    fetch(sw.action, {method: "POST", body: new FormData(sw), headers: {"X-Requested-With": "fetch"}, credentials: "same-origin"})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        btn.disabled = false;
        if (!data.ok) { window.alert(data.error || "Не сохранено."); return; }
        var state = card && card.querySelector("[data-state]");
        if (state) {
          state.textContent = data.on ? "включено" : "выключено";
          state.className = "badge " + (data.on ? "badge--ok" : "badge--warn");
        }
        input.value = data.on ? "0" : "1";
        btn.textContent = (data.on ? "Выключить" : "Включить") + " · сохранено ✓";
      })
      .catch(function () { btn.disabled = false; sw.submit(); });
  });
})();
