(function () {
  'use strict';
  var form = document.querySelector('[data-wheel-filters]');
  if (!form) return;
  var details = form.querySelector('[data-wheel-details]');
  var more = form.querySelector('[data-wheel-more]');
  var car = form.querySelector('[data-wheel-car-panel]');
  var carToggle = form.querySelector('[data-wheel-car-toggle]');
  var columns = document.querySelector('.wheel-columns');
  if (columns) {
    var columnsForm = columns.querySelector('.wheel-columns-form');
    var placeColumns = function () {
      if (!columns.open) return;
      var rect = columns.querySelector('summary').getBoundingClientRect();
      var width = columnsForm.offsetWidth, height = columnsForm.offsetHeight;
      var left = Math.max(16, Math.min(window.innerWidth - width - 16, rect.right - width));
      var bottomGap = window.matchMedia('(max-width: 760px)').matches ? 76 : 16;
      var top = Math.max(16, Math.min(window.innerHeight - height - bottomGap, rect.bottom + 4));
      columnsForm.style.left = left + 'px';
      columnsForm.style.top = top + 'px';
      columnsForm.style.right = 'auto';
    };
    columns.addEventListener('toggle', placeColumns);
    window.addEventListener('resize', placeColumns);
    document.addEventListener('scroll', placeColumns, true);
    document.addEventListener('click', function (event) {
      if (columns.open && !columns.contains(event.target)) columns.open = false;
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && columns.open) { columns.open = false; columns.querySelector('summary').focus(); }
    });
  }
  carToggle.addEventListener('click', function () {
    car.hidden = !car.hidden;
    carToggle.setAttribute('aria-expanded', String(!car.hidden));
  });
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-wheel-edit]');
    if (!button) return;
    var cell = document.getElementById('wheel-price-' + button.dataset.wheelEdit);
    if (cell) { cell.open = true; cell.scrollIntoView({block: 'nearest'}); var input = cell.querySelector('[name=value]'); if (input) input.focus(); }
  });
  details.addEventListener('toggle', function () { more.value = details.open ? '1' : '0'; });
  form.addEventListener('change', function (event) {
    var names = ['car_make', 'car_year', 'car_model', 'car_variant'];
    var index = names.indexOf(event.target.name);
    if (index >= 0) names.slice(index + 1).forEach(function (name) {
      var field = form.querySelector('[name="' + name + '"]');
      if (field) field.value = '';
    });
    if (event.target.matches('select, input[type="number"]')) form.requestSubmit();
  });
}());
