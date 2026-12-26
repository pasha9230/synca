// Фото с телефона (2–10 МБ) уменьшается в браузере до 1600 px (JPEG) до отправки, иначе не пройдёт по размеру запроса (1 МБ).
// window.tiresPhoto.shrink — для ответа в чат (app.js, часть 7: форма уходит своим запросом).
// <input type="file" data-shrink-photo> — для обычной формы (чек водителя, чек в ДДС): выбранное фото заменяется уменьшенным прямо в поле,
// форма отправляется как всегда. PDF и небольшие файлы не трогаем; браузер не открыл фото (HEIC) — файл остаётся как есть, с подсказкой.
(function () {
  "use strict";
  var SIDE = 1600, RAW_MAX = 900 * 1024;
  var shrink = function (file) {
    return new Promise(function (resolve, reject) {
      // the photo is read as a data: address: the policy of the panel allows images from data: but not from blob:, so a blob: picture never opened
      var reader = new FileReader(), img = new Image();
      img.onload = function () {
        var scale = Math.min(1, SIDE / Math.max(img.naturalWidth, img.naturalHeight));
        var canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
        var ctx = canvas.getContext("2d");
        ctx.fillStyle = "#fff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        var encode = function (quality) {                                // a very detailed photo is encoded again, coarser, until it fits the request
          canvas.toBlob(function (blob) {
            if (!blob) { reject(new Error("toBlob")); return; }
            if (blob.size > RAW_MAX && quality > 0.5) { encode(quality - 0.15); return; }
            resolve(blob);
          }, "image/jpeg", quality);
        };
        encode(0.85);
      };
      img.onerror = function () { reject(new Error("decode")); };
      reader.onload = function () { img.src = reader.result; };
      reader.onerror = function () { reject(new Error("read")); };
      reader.readAsDataURL(file);
    });
  };
  window.tiresPhoto = {shrink: shrink, rawMax: RAW_MAX};

  var say = function (input, text) {
    var note = input.form && input.form.querySelector("[data-shrink-note]");
    if (note) note.textContent = text;
  };
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (!input.matches || !input.matches("input[type=file][data-shrink-photo]")) return;
    var file = input.files && input.files[0];
    input.shrinking = null;                                             // an earlier photo still being made smaller no longer matters
    say(input, "");
    if (!file || !/^image\//.test(file.type) || file.size <= RAW_MAX || !window.DataTransfer) return;
    say(input, "Уменьшаем фото…");
    var job = shrink(file).then(function (blob) {
      if (input.shrinking !== job) return;                              // another file was chosen meanwhile
      if (blob.size < file.size) {
        var box = new DataTransfer();
        box.items.add(new File([blob], file.name.replace(/\.[^.]*$/, "") + ".jpg", {type: "image/jpeg"}));
        input.files = box.files;
      }
      say(input, "Фото уменьшено, можно отправлять.");
    }).catch(function () {
      if (input.shrinking === job) say(input, "Браузер не смог уменьшить это фото. Если оно не отправится, сохраните его как JPEG.");
    }).then(function () { if (input.shrinking === job) input.shrinking = null; });
    input.shrinking = job;
  });
  // «Отправить» раньше, чем фото готово: форма ждёт его и уходит сама, один раз. На пути вниз — раньше «отправлено» (data-once, app.js).
  document.addEventListener("submit", function (e) {
    var form = e.target, input = form.querySelector && form.querySelector("input[type=file][data-shrink-photo]");
    if (!input || !input.shrinking) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (form.waitsPhoto) return;
    form.waitsPhoto = true;
    var button = e.submitter || undefined;
    var go = function () {
      if (input.shrinking) { input.shrinking.then(go); return; }        // the photo was changed while the form waited
      form.waitsPhoto = false;
      if (form.requestSubmit) form.requestSubmit(button); else form.submit();
    };
    input.shrinking.then(go);
  }, true);
})();
