(function () {
  var picker = document.querySelector('form[data-image-picker]');
  if (picker) picker.addEventListener('submit', function () {
    picker.querySelector('[data-image-loading]').hidden = false;
    picker.querySelector('button').disabled = true;
  });
  var image = document.querySelector('[data-anpr-image]');
  if (image) {
    var imageStatus = document.querySelector('[data-image-status]');
    function ready() {
      imageStatus.textContent = '✓ Original synthetic image loaded from ANPR';
    }
    function failed() {
      image.hidden = true;
      imageStatus.textContent = '⚠ Image unavailable. ANPR may be offline or its evidence changed. Reload the preview to check.';
    }
    image.addEventListener('load', ready);
    image.addEventListener('error', failed);
    if (image.complete) { if (image.naturalWidth) ready(); else failed(); }
  }
  var attach = document.querySelector('form[data-attach]');
  if (attach) attach.addEventListener('submit', async function (event) {
    event.preventDefault();
    var body = new FormData(attach);
    attach.querySelector('[name="write_key"]').value = '';
    var button = attach.querySelector('button[type="submit"]');
    var status = attach.querySelector('[data-attach-status]');
    button.disabled = true;
    status.hidden = false;
    status.textContent = 'Attaching source…';
    try {
      var response = await fetch('/sources', {method: 'POST', body: body,
                                             headers: {'Accept': 'application/json'}});
      if (!response.ok) throw new Error();
      var result = await response.json();
      window.location.assign(result.redirect);
    } catch (error) {
      status.textContent = '⚠ Attach did not return success. Reload Sources to inspect access before trying again.';
      document.getElementById('navigation-busy').hidden = true;
    }
  });
  var edit = document.querySelector('form[data-plate-edit]');
  if (edit) edit.addEventListener('submit', function (event) {
    if (!window.confirm('Change plate_text from "' + edit.dataset.before + '" to "' +
                        edit.querySelector('[name="plate_text"]').value + '"?')) {
      event.preventDefault();
      return;
    }
    edit.querySelector('button[type="submit"]').disabled = true;
  });
})();
(function () {
  var source = document.getElementById('registry-source');
  var relation = document.getElementById('registry-relation');
  function relations() {
    if (!source || !relation) return;
    Array.from(relation.options).forEach(function (option) {
      option.hidden = option.dataset.source !== source.value;
      option.disabled = option.hidden;
    });
    if (relation.selectedOptions[0].disabled) {
      relation.value = Array.from(relation.options).find(function (o) { return !o.disabled; }).value;
    }
  }
  if (source) { source.addEventListener('change', relations); relations(); }
  document.querySelectorAll('form[data-editor-load],form[data-editor-save]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (event.submitter && event.submitter.name) {
        var action = document.createElement('input'); action.type = 'hidden';
        action.name = event.submitter.name; action.value = event.submitter.value; form.appendChild(action);
      }
      form.querySelectorAll('button[type="submit"]').forEach(function (b) { b.disabled = true; });
      var status = form.querySelector('[data-editor-loading]'); if (status) status.hidden = false;
    });
  });
})();
(function () {
  // Typing is an explicit value choice. Never silently discard it under a default NULL.
  document.querySelectorAll('form[action="/data/review"] [name^="v__"]').forEach(function (field) {
    var unknown = field.form.querySelector('[name="null__' + field.name.slice(3) + '"]');
    if (!unknown) return;
    function supplied() { unknown.checked = false; }
    field.addEventListener('input', supplied);
    field.addEventListener('change', supplied);
  });
})();
