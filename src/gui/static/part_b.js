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
      window.SetuState.set(imageStatus, 'success', 'Original synthetic image loaded from ANPR');
    }
    function failed() {
      image.hidden = true;
      window.SetuState.set(imageStatus, 'warning', 'Image unavailable. ANPR may be offline or its evidence changed. Reload the preview to check.');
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
    window.SetuState.set(status, 'info', 'Attaching source…');
    try {
      var response = await fetch('/sources', {method: 'POST', body: body,
                                             headers: {'Accept': 'application/json'}});
      if (!response.ok) throw new Error();
      var result = await response.json();
      window.location.assign(result.redirect);
    } catch (error) {
      window.SetuState.set(status, 'warning', 'Attach did not return success. Reload Sources to inspect access before trying again.');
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

(function () {
  var tabs = Array.from(document.querySelectorAll('[data-input-tabs] [role="tab"]'));
  function select(tab, focus) {
    tabs.forEach(function (item) {
      var chosen = item === tab;
      item.setAttribute('aria-selected', String(chosen)); item.tabIndex = chosen ? 0 : -1;
      document.getElementById(item.getAttribute('aria-controls')).hidden = !chosen;
    });
    if (focus) tab.focus();
  }
  tabs.forEach(function (tab, index) {
    tab.addEventListener('click', function () { select(tab, false); });
    tab.addEventListener('keydown', function (event) {
      var next = event.key === 'ArrowRight' ? (index+1)%tabs.length :
        event.key === 'ArrowLeft' ? (index+tabs.length-1)%tabs.length :
        event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length-1 : null;
      if (next === null) return; event.preventDefault(); select(tabs[next], true);
    });
  });
  var current = tabs.find(function (t) { return t.getAttribute('aria-selected') === 'true'; });
  if (current) select(current, false);
})();
