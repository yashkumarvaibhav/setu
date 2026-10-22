(function () {
  'use strict';
  var root = document.querySelector('[data-ocr]');
  if (!root) return;
  var byId = function (id) { return document.getElementById(id); };
  var RESERVED_STATE = 'ZZ'; // must equal gui.plate.RESERVED_STATE; a test pins the two together
  var runs = [], file = null, stored = null, active = false, generation = 0, drag = null, objectURL = null;
  var requestFocus = null;
  var edges = ['left', 'top', 'right', 'bottom'];
  var status = byId('ocr-status'), editor = byId('ocr-editor'), image = byId('ocr-preview');
  function node(tag, text, parent, cls) {
    var element = document.createElement(tag);
    if (text !== null) element.textContent = text;
    if (cls) element.className = cls;
    if (parent) parent.appendChild(element);
    return element;
  }
  function details(parent, title, value) {
    var d = node('details', null, parent);
    node('summary', title, d);
    d.addEventListener('toggle', function () {
      if (d.open && !d.querySelector('pre')) node('pre', JSON.stringify(value, null, 2), d, 'evidence-json');
      if (!d.open && d.querySelector('pre')) d.querySelector('pre').remove();
    });
  }
  function busy(value) {
    if (value && !active) requestFocus = document.activeElement;
    active = value;
    root.querySelectorAll('button').forEach(function (b) { b.disabled = value; });
    byId('ocr-reset').disabled = false; cameraButtons();
    if (!value && requestFocus && requestFocus.isConnected && document.activeElement === document.body) requestFocus.focus();
  }
  function drawCrop() {
    var c = edges.map(function (e) { return Number(byId('crop-' + e).value); });
    var box = byId('ocr-crop');
    box.hidden = c[2] <= c[0] || c[3] <= c[1];
    box.style.left = c[0] + '%'; box.style.top = c[1] + '%';
    box.style.width = (c[2] - c[0]) + '%'; box.style.height = (c[3] - c[1]) + '%';
  }
  edges.forEach(function (e) { byId('crop-' + e).addEventListener('input', drawCrop); });
  function point(event) {
    var b = image.getBoundingClientRect();
    return [Math.max(0, Math.min(100, (event.clientX - b.left) / b.width * 100)),
            Math.max(0, Math.min(100, (event.clientY - b.top) / b.height * 100))];
  }
  var wrap = byId('ocr-image-wrap');
  wrap.addEventListener('pointerdown', function (event) {
    if (active || event.button !== 0) return;
    event.preventDefault(); drag = point(event); wrap.setPointerCapture(event.pointerId);
  });
  wrap.addEventListener('pointermove', function (event) {
    if (!drag) return;
    var p = point(event), v = [Math.min(p[0], drag[0]), Math.min(p[1], drag[1]),
                              Math.max(p[0], drag[0]), Math.max(p[1], drag[1])];
    edges.forEach(function (e, i) { byId('crop-' + e).value = v[i].toFixed(1); });
    drawCrop();
  });
  wrap.addEventListener('pointerup', function () { drag = null; });
  wrap.addEventListener('pointercancel', function () { drag = null; });
  function reset() {
    window.dispatchEvent(new Event('setu:reset-search'));
    generation++; if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null; runs = []; file = null; stored = null; drag = null;
    stopCamera(); byId('camera-file').value = '';
    byId('ocr-file').value = ''; image.removeAttribute('src'); editor.hidden = true;
    byId('ocr-hypotheses').replaceChildren(); byId('ocr-results').replaceChildren();
    byId('ocr-boxes').replaceChildren(); byId('ocr-correction').value = '';
    byId('ocr-reason').value = ''; byId('ocr-crop').hidden = true;
    edges.forEach(function (e, i) { byId('crop-' + e).value = i < 2 ? 0 : 100; });
    // Clear server-rendered typed results and source preview on the new-search action too.
    document.querySelectorAll('.anpr-preview').forEach(function (e) { e.remove(); });
    document.querySelectorAll('[data-typed-results]').forEach(function (e) { e.replaceChildren(); });
    byId('plate').value = '';
    document.querySelectorAll('[data-query-context] input').forEach(function (input) { input.value = ''; });
    busy(false); window.SetuState.set(status, 'info', 'New search. Image, raw reads and correction cleared.');
  }
  byId('ocr-reset').addEventListener('click', reset);
  function show(result) {
    var run = runs.length;
    runs.push(result);
    if (result.preview_base64) {
      if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null;
      image.src = 'data:image/jpeg;base64,' + result.preview_base64;
      // Avoid retaining a second copy of the photo in the OCR history.
      delete result.preview_base64; editor.hidden = false;
    }
    var states = {ok:'OCR hypotheses ready', no_region:'No plate located. Crop by hand and re-run OCR.',
      no_text:'Region found but no text read. Adjust the crop or enter Correct read.',
      budget:'OCR time budget hit. Results may be partial; crop tightly and re-run OCR.',
      engine_error:'OCR engine unavailable or failed. Enter Correct read or retry.'};
    window.SetuState.set(status, result.state === 'ok' ? 'success' : 'warning', states[result.state] + ' · ' + Math.round(result.elapsed_ms) + ' ms · ' +
      result.calls + ' OCR calls · ' + result.version + (result.truncations.length ? ' · ' + result.truncations.join('; ') : ''));
    byId('ocr-boxes').replaceChildren();
    result.regions.forEach(function (r) {
      var mark = node('div', null, byId('ocr-boxes'), 'ocr-region');
      node('span', r.id, mark, 'ocr-region-label');
      mark.style.left = r.box[0]/result.width*100+'%';
      mark.style.top = r.box[1]/result.height*100+'%';
      mark.style.width = r.box[2]/result.width*100+'%';
      mark.style.height = r.box[3]/result.height*100+'%';
    });
    var section = node('section', null, byId('ocr-hypotheses'));
    node('h3', 'Read ' + (run + 1) + (result.manual_crop ? ' · manual crop' : ' · automatic regions'), section);
    result.regions.forEach(function (region) {
      var group = node('fieldset', null, section);
      node('legend', 'Region ' + region.id + ' · ' + region.method, group);
      var use = node('button', 'Use region as crop', group, 'btn btn--ghost'); use.type = 'button';
      use.addEventListener('click', function () {
        var values = [region.box[0]/result.width, region.box[1]/result.height,
          (region.box[0]+region.box[2])/result.width, (region.box[1]+region.box[3])/result.height];
        edges.forEach(function (e, i) { byId('crop-'+e).value = (values[i]*100).toFixed(1); });
        drawCrop(); image.scrollIntoView({block:'center'});
      });
      var readings = result.hypotheses.filter(function (h) { return h.region_id === region.id; });
      var grouped = new Map();
      readings.forEach(function (h) {
        if (!grouped.has(h.text)) grouped.set(h.text, []);
        grouped.get(h.text).push(h);
      });
      grouped.forEach(function (variants, text) {
        var label = node('label', null, group, 'ocr-choice tnum');
        var check = node('input', null, label); check.type = 'checkbox';
        check.dataset.run = run; check.dataset.hypothesis = variants[0].id;
        check.dataset.variants = JSON.stringify(variants.map(function (h) { return h.id; }));
        check.checked = true;
        node('span', variants.length+' of '+readings.length+' OCR variants read '+text, label);
        // A photo can show a real vehicle: only a reading from the reserved synthetic block
        // may become an ANPR tuple, through the reviewed, audited Insert form. The server
        // enforces the same gate; this only avoids offering a link it would refuse.
        // ZZBH could be a Bharat plate with its leading year misread as ZZ.
        if (result.origin && result.origin.kind === 'transient upload' &&
            text.indexOf(RESERVED_STATE) === 0 && text.indexOf(RESERVED_STATE + 'BH') !== 0) {
          var best = variants.reduce(function (a, b) { return b.confidence > a.confidence ? b : a; });
          var link = node('a', 'Create ANPR read from ' + text, group, 'btn btn--ghost');
          link.href = '/data?' + new URLSearchParams({source:'anpr', relation:'plate_reads', new:'true',
            ocr_text:text, ocr_confidence:String(Math.max(0, best.confidence)),
            ocr_variant:best.variant_id});
          link.target = '_blank'; link.rel = 'noopener';
        }
      });
    });
    details(section, 'Raw hypotheses, boxes and transform evidence', result);
  }
  async function read(crop) {
    if (active) return;
    if (!file && !stored) { window.SetuState.set(status, 'warning', 'Choose a photo or stored ANPR image first.'); return; }
    byId('ocr-results').replaceChildren();
    var current = generation; busy(true); window.SetuState.set(status, 'info', 'Locating plates and reading text…');
    var params = new URLSearchParams();
    if (stored) params.set('read_id', stored);
    if (crop) params.set('crop', crop.join(','));
    try {
      var response = await fetch('/ocr?' + params, {method:'POST',
        headers:{'X-CSRF-Token':root.dataset.csrf, 'Content-Type':'application/octet-stream'},
        body:stored ? null : file});
      var result = await response.json();
      if (current !== generation) return;
      if (!response.ok) throw new Error(result.detail || 'OCR unavailable');
      show(result);
    } catch (error) {
      if (current === generation) window.SetuState.set(status, 'warning', '' + error.message + '. Adjust the crop, retry or use Correct read.');
    } finally { if (current === generation) busy(false); }
  }
  function useFile(selected) {
    // A file input still fires while a read is active; never pair new pixels with old reads.
    if (active) { window.SetuState.set(status, 'warning', 'Wait for the active image to finish, then try again.'); return; }
    if (!selected) { window.SetuState.set(status, 'warning', 'Choose a JPEG or PNG photo.'); return; }
    if (selected.size > 10*1024*1024) { window.SetuState.set(status, 'warning', 'Image exceeds 10 MiB.'); return; }
    // A new input clears older raw reads; crop re-runs retain all earlier reads.
    runs = []; byId('ocr-hypotheses').replaceChildren(); byId('ocr-results').replaceChildren();
    byId('ocr-correction').value = ''; byId('ocr-reason').value = '';
    file = selected; stored = null; byId('ocr-crop').hidden = true;
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = URL.createObjectURL(file); image.src = objectURL; editor.hidden = false; read(null);
  }
  byId('ocr-upload').addEventListener('click', function () { useFile(byId('ocr-file').files[0]); });
  // Live camera: one captured frame becomes a transient JPEG, read exactly like an upload.
  // Nothing is streamed to the server; only the captured frame is sent to /ocr.
  var video = byId('camera-video'), cameraStatus = byId('camera-status'), stream = null;
  function cameraButtons() {
    byId('camera-start').disabled = !!stream; byId('camera-capture').disabled = !stream || active;
    byId('camera-stop').disabled = !stream;
  }
  function stopCamera() {
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
    stream = null; video.srcObject = null; video.hidden = true; cameraButtons();
  }
  byId('camera-start').addEventListener('click', async function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      window.SetuState.set(cameraStatus, 'warning', 'Camera unavailable here: open the console at http://127.0.0.1:7200 or over HTTPS, or use the camera app field below.');
      return;
    }
    window.SetuState.set(cameraStatus, 'info', 'Waiting for camera permission…');
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio:false,
        video:{facingMode:{ideal:'environment'}, width:{ideal:1920}, height:{ideal:1080}}});
      video.srcObject = stream; video.hidden = false; await video.play();
      window.SetuState.set(cameraStatus, 'success', 'Camera on. Fill the frame with the plate, hold steady, then Capture.');
    } catch (error) {
      stopCamera();
      var why = error && error.name === 'NotAllowedError' ? 'permission denied' :
        error && error.name === 'NotFoundError' ? 'no camera found' : 'camera could not start';
      window.SetuState.set(cameraStatus, 'warning', 'Camera ' + why + '. Use the camera app field or Upload photo instead.');
    }
    cameraButtons();
  });
  byId('camera-stop').addEventListener('click', function () {
    stopCamera(); window.SetuState.set(cameraStatus, 'info', 'Camera off.');
  });
  byId('camera-capture').addEventListener('click', function () {
    if (!stream || !video.videoWidth) { window.SetuState.set(cameraStatus, 'warning', 'Camera is not ready yet.'); return; }
    var canvas = document.createElement('canvas');
    // The captured frame is never mirrored, unlike some selfie previews.
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(function (blob) {
      if (!blob) { window.SetuState.set(cameraStatus, 'warning', 'Capture failed; try again.'); return; }
      window.SetuState.set(cameraStatus, 'success', 'Captured ' + canvas.width + ' × ' + canvas.height + ' frame. Camera still on for a retake.');
      useFile(blob);
    }, 'image/jpeg', 0.92);
  });
  byId('camera-file').addEventListener('change', function () { useFile(byId('camera-file').files[0]); });
  if (byId('ocr-stored')) byId('ocr-stored').addEventListener('click', function () {
    runs = []; byId('ocr-hypotheses').replaceChildren(); byId('ocr-results').replaceChildren();
    byId('ocr-correction').value = ''; byId('ocr-reason').value = '';
    file = null; stored = root.dataset.read;
    if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null;
    image.src = root.dataset.preview; editor.hidden = false; byId('ocr-crop').hidden = true; read(null);
  });
  byId('ocr-recrop').addEventListener('click', function () {
    read(edges.map(function (e) { return Number(byId('crop-'+e).value)/100; }));
  });
  byId('ocr-search').addEventListener('submit', async function (event) {
    event.preventDefault(); if (active) return;
    var queries = Array.from(root.querySelectorAll('[data-hypothesis]:checked')).flatMap(function (c) {
      var r = runs[Number(c.dataset.run)], ids = JSON.parse(c.dataset.variants);
      return r.hypotheses.filter(function (h) { return ids.includes(h.id); }).map(function (h) {
        return {text:h.text, origin:'ocr', hypothesis_id:h.id, region_id:h.region_id,
                hypothesis:h, image_origin:r.origin};
      });
    });
    if (queries.length > 32) { window.SetuState.set(status, 'warning', 'Select at most 32 raw hypotheses.'); return; }
    byId('ocr-results').replaceChildren();
    var current = generation; busy(true); window.SetuState.set(status, 'info', 'Reading current snapshots from all five registries and ranking vehicles…');
    var context = window.SetuMatches.context();
    if (stored) context.read_id = Number(stored);
    try {
      var response = await fetch('/match/hypotheses', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({csrf:root.dataset.csrf, queries:queries,
          correction:byId('ocr-correction').value, reason:byId('ocr-reason').value, context:context})});
      var result = await response.json();
      if (current !== generation) return;
      if (!response.ok) throw new Error(result.detail || 'Search unavailable');
      window.SetuMatches.render(byId('ocr-results'), result);
      window.SetuState.set(status, 'success', 'Current search returned. Review source coverage and candidate evidence.');
    } catch (error) { if (current === generation) window.SetuState.set(status, 'warning', ''+error.message); }
    finally { if (current === generation) busy(false); }
  });
  // Do not let back/forward cache preserve a transient photo after navigation.
  window.addEventListener('pagehide', reset);
})();
