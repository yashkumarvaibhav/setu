(function () {
  'use strict';
  var forms = document.querySelectorAll('form[data-cleanse-busy]');
  function idle(form) {
    delete form.dataset.submitting;
    var s = form.querySelector('[data-busy-status]');
    if (s) s.hidden = true;
    form.querySelectorAll('button[type="submit"]').forEach(function (b) {
      if (!b.hasAttribute('aria-describedby')) b.disabled = false;
      b.removeAttribute('aria-busy');
    });
  }
  forms.forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (form.dataset.submitting) { event.preventDefault(); return; }
      form.dataset.submitting = '1';
      var s = form.querySelector('[data-busy-status]');
      if (s) s.hidden = false;
      form.querySelectorAll('button[type="submit"]').forEach(function (b) {
        b.disabled = true; b.setAttribute('aria-busy', 'true');
      });
    });
  });
  // A page restored from the back/forward cache must not stay disabled.
  window.addEventListener('pageshow', function () { forms.forEach(idle); });

  var action = document.querySelector('[data-action]');
  var valueField = document.querySelector('[data-value-field]');
  if (action && valueField) {
    var sync = function () { valueField.hidden = action.value !== 'propose_value'; };
    action.addEventListener('change', sync); sync();
  }

  // Optional OCR plate evidence from the stored ANPR image. It only links records;
  // it never supplies make, model, colour or body.
  var root = document.querySelector('[data-cleanse-ocr]');
  if (!root) return;
  var button = root.querySelector('[data-ocr-read]');
  var status = root.querySelector('[data-ocr-status]');
  var list = root.querySelector('[data-ocr-hypotheses]');
  var readId = root.querySelector('[data-read-id]');
  var hidden = root.querySelector('[data-inputs-json]');
  var preview = root.querySelector('form[data-preview-form]');
  var readings = [];
  function clear(message, tone) {
    readings = []; list.replaceChildren(); hidden.value = '';
    window.SetuState.set(status, tone || 'info', message);
  }
  readId.addEventListener('input', function () {
    if (readings.length) clear('Read ID changed; earlier OCR readings were cleared.');
  });
  button.addEventListener('click', async function () {
    var id = readId.value.trim();
    if (!/^[0-9]{1,19}$/.test(id)) { window.SetuState.set(status, 'warning', 'Enter an ANPR read ID first.'); return; }
    var restoreFocus = document.activeElement === button;
    button.disabled = true; clear('Reading the stored ANPR image locally…');
    try {
      var response = await fetch('/ocr?read_id=' + encodeURIComponent(id), {
        method: 'POST', headers: {'X-CSRF-Token': root.dataset.csrf}});
      var result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'OCR unavailable');
      var seen = {};
      result.hypotheses.forEach(function (h, i) {
        if (seen[h.text]) return;
        seen[h.text] = true;
        readings.push({text: h.text, origin: 'ocr', hypothesis_id: h.id, region_id: h.region_id,
                       hypothesis: h, image_origin: result.origin});
        var label = document.createElement('label');
        label.className = 'cleanse-ocr-choice';
        var box = document.createElement('input');
        box.type = 'checkbox'; box.value = String(readings.length - 1); box.checked = i === 0;
        label.appendChild(box);
        label.appendChild(document.createTextNode(h.text + ' (OCR ' + h.region_id + '/' + h.variant_id + ')'));
        list.appendChild(label);
      });
      window.SetuState.set(status, readings.length ? 'success' : 'warning', readings.length
        ? '' + readings.length + ' distinct OCR reading(s). Selected readings replace the recorded plate for the witness link.'
        : 'No plate text read from the image. The recorded plate will be used.');
    } catch (error) {
      clear(error.message + '. The recorded or typed plate will be used.', 'warning');
    } finally { button.disabled = false; if (restoreFocus) button.focus(); }
  });
  preview.addEventListener('submit', function () {
    var chosen = Array.from(list.querySelectorAll('input:checked')).map(function (c) {
      return readings[Number(c.value)];
    });
    hidden.value = chosen.length ? JSON.stringify(chosen.slice(0, 32)) : '';
  });
  window.addEventListener('pagehide', function () { clear(''); });
})();
