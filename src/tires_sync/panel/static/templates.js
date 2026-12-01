/* «Шаблоны сообщений»: a click on a variable puts it into the text of the same form, where the cursor is; a variable the text cannot have
   is named under the field while typing (the server refuses it at «Сохранить»); «Предпросмотр» shows the text on an example order. */
(function () {
  function checkUnknown(area) {
    var form = area.closest("form"), out = form && form.querySelector("[data-unknown]");
    if (!out || !area.hasAttribute("data-vars")) return;
    var allowed = area.getAttribute("data-vars").split(","), seen = [], re = /\{([^{}]*)\}/g, m;
    while ((m = re.exec(area.value)) !== null) {
      if (allowed.indexOf(m[1]) < 0 && seen.indexOf(m[1]) < 0) seen.push(m[1]);
    }
    out.hidden = !seen.length;
    out.textContent = seen.length ? "Неизвестная переменная: " + seen.map(function (v) { return "{" + v + "}"; }).join(", ") +
      ". Такой текст не сохранится: выберите переменную из списка справа." : "";
  }

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-insert]");
    if (!btn) return;
    var form = btn.closest("form"), area = form && form.querySelector("textarea[name=body]");
    if (!area || area.disabled) return;
    e.preventDefault();
    var put = btn.getAttribute("data-insert"), at = area.selectionStart, end = area.selectionEnd;
    if (typeof at !== "number") { at = end = area.value.length; }
    area.value = area.value.slice(0, at) + put + area.value.slice(end);
    area.focus();
    area.selectionStart = area.selectionEnd = at + put.length;
    checkUnknown(area);
  });

  document.addEventListener("input", function (e) {
    if (e.target.matches && e.target.matches("textarea[data-vars]")) checkUnknown(e.target);
  });

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-preview]");
    if (!btn) return;
    e.preventDefault();
    var form = btn.closest("form"), out = form.querySelector("[data-preview-out]");
    if (!out) return;
    var head = out.querySelector("[data-preview-head]"), pre = out.querySelector("pre");
    var data = new FormData();
    data.append("csrf", form.querySelector("input[name=csrf]").value);
    data.append("key", form.querySelector("input[name=key]").value);
    data.append("body", form.querySelector("textarea[name=body]").value);
    var order = document.getElementById("tpl-preview-order");
    data.append("order", order ? order.value : "");
    btn.disabled = true;
    fetch("/orders/templates/text/preview", {method: "POST", body: data, headers: {"X-Requested-With": "fetch"}, credentials: "same-origin"})
      .then(function (r) { return r.json(); })
      .then(function (res) {
        out.hidden = false;
        if (!res.ok) { head.textContent = res.error || "Не удалось показать."; pre.textContent = ""; pre.hidden = true; return; }
        var notes = [res.order ? "Пример: заказ №" + res.order + ". Не отправляется." : "Заказов пока нет: данные заказа показаны названиями."];
        if (res.unknown.length) notes.push("Неизвестные переменные: " + res.unknown.map(function (v) { return "{" + v + "}"; }).join(", ") + ".");
        if (res.missing.length) notes.push("У этого заказа нет: " + res.missing.join(", ") + " — такое сообщение само не уйдёт, менеджеру будет задача.");
        head.textContent = notes.join(" ");
        pre.hidden = false;
        pre.textContent = res.text;
      })
      .catch(function () { out.hidden = false; head.textContent = "Не удалось показать: проверьте связь и попробуйте ещё раз."; pre.hidden = true; })
      .then(function () { btn.disabled = false; });
  });
})();
