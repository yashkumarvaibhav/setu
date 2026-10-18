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
