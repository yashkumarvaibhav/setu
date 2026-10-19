(function () {
  'use strict';
  var root = document.querySelector('[data-ocr]');
  if (!root) return;
  var byId = function (id) { return document.getElementById(id); };
  var runs = [], file = null, stored = null, active = false, generation = 0, drag = null, objectURL = null;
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
    active = value;
    root.querySelectorAll('button').forEach(function (b) { b.disabled = value; });
    byId('ocr-reset').disabled = false;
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
    generation++; if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null; runs = []; file = null; stored = null; drag = null;
    byId('ocr-file').value = ''; image.removeAttribute('src'); editor.hidden = true;
    byId('ocr-hypotheses').replaceChildren(); byId('ocr-results').replaceChildren();
    byId('ocr-boxes').replaceChildren(); byId('ocr-correction').value = '';
    byId('ocr-reason').value = ''; byId('ocr-crop').hidden = true;
    edges.forEach(function (e, i) { byId('crop-' + e).value = i < 2 ? 0 : 100; });
    // Clear server-rendered typed results and source preview on the new-search action too.
    document.querySelectorAll('.anpr-preview, [data-typed-results]').forEach(function (e) { e.remove(); });
    byId('plate').value = '';
    busy(false); status.textContent = 'ⓘ New search. Image, raw reads and correction cleared.';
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
    var states = {ok:'✓ OCR hypotheses ready', no_region:'⚠ No plate located. Crop by hand and re-run OCR.',
      no_text:'⚠ Region found but no text read. Adjust the crop or enter Correct read.',
      budget:'⚠ OCR time budget hit. Results may be partial; crop tightly and re-run OCR.',
      engine_error:'⚠ OCR engine unavailable or failed. Enter Correct read or retry.'};
    status.textContent = states[result.state] + ' · ' + Math.round(result.elapsed_ms) + ' ms · ' +
      result.calls + ' OCR calls · ' + result.version + (result.truncations.length ? ' · ' + result.truncations.join('; ') : '');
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
    var chosen = new Set();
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
      result.hypotheses.filter(function (h) { return h.region_id === region.id; }).forEach(function (h) {
        var label = node('label', null, group, 'ocr-choice tnum');
        var check = node('input', null, label); check.type = 'checkbox';
        check.dataset.run = run; check.dataset.hypothesis = h.id;
        var key = h.region_id + ':' + h.text;
        check.checked = !chosen.has(key); chosen.add(key);
        node('span', h.text + ' · ' + h.variant_id + ' · confidence ' + h.confidence.toFixed(1), label);
      });
    });
    details(section, 'Raw hypotheses, boxes and transform evidence', result);
  }
  async function read(crop) {
    if (active) return;
    if (!file && !stored) { status.textContent = '⚠ Choose a photo or stored ANPR image first.'; return; }
    byId('ocr-results').replaceChildren();
    var current = generation; busy(true); status.textContent = 'ⓘ Locating plates and reading text…';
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
      if (current === generation) status.textContent = '⚠ ' + error.message + '. Adjust the crop, retry or use Correct read.';
    } finally { if (current === generation) busy(false); }
  }
  byId('ocr-upload').addEventListener('click', function () {
    var selected = byId('ocr-file').files[0];
    if (!selected) { status.textContent = '⚠ Choose a JPEG or PNG photo.'; return; }
    if (selected.size > 10*1024*1024) { status.textContent = '⚠ Image exceeds 10 MiB.'; return; }
    // A new input clears older raw reads; crop re-runs retain all earlier reads.
    runs = []; byId('ocr-hypotheses').replaceChildren(); byId('ocr-results').replaceChildren();
    byId('ocr-correction').value = ''; byId('ocr-reason').value = '';
    file = selected; stored = null; byId('ocr-crop').hidden = true;
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = URL.createObjectURL(file); image.src = objectURL; editor.hidden = false; read(null);
  });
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
    var queries = Array.from(root.querySelectorAll('[data-hypothesis]:checked')).map(function (c) {
      var r = runs[Number(c.dataset.run)], h = r.hypotheses.find(function (h) { return h.id === c.dataset.hypothesis; });
      return {text:h.text, origin:'ocr', hypothesis_id:h.id, region_id:h.region_id,
              hypothesis:h, image_origin:r.origin};
    });
    if (queries.length > 32) { status.textContent = '⚠ Select at most 32 raw hypotheses.'; return; }
    byId('ocr-results').replaceChildren();
    var current = generation; busy(true); status.textContent = 'ⓘ Reading current RTO / ANPR snapshots and ranking vehicles…';
    try {
      var response = await fetch('/match/hypotheses', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({csrf:root.dataset.csrf, queries:queries,
          correction:byId('ocr-correction').value, reason:byId('ocr-reason').value})});
      var result = await response.json();
      if (current !== generation) return;
      if (!response.ok) throw new Error(result.detail || 'Search unavailable');
      var out = byId('ocr-results'); out.replaceChildren();
      node('h2', (result.complete ? '✓ ' : '⚠ ') + result.message, out);
      node('p', result.candidates.length + ' candidates · '+Math.round(result.elapsed_ms)+' ms · provisional '+result.config.version, out, 'tnum');
      node('p', 'Coverage: RTO / ANPR only. Approximate candidates require review; they do not file a case.', out);
      result.sources.forEach(function (s) { node('p', (s.state === 'no-response' || s.state === 'incomplete' ? '⚠ ' : '✓ ') +
        s.source_id.toUpperCase() + ' · ' + s.state.replaceAll('-', ' ') + ' · ' + (s.reason || '') +
        (s.snapshot ? ' · observed '+s.snapshot.observed_at+' · '+s.snapshot.rows_returned+' rows' : ''), out); });
      details(out, 'Search input, raw OCR and separate correction', {inputs:result.inputs,raw_inputs:result.raw_inputs});
      var cards = node('div', null, out, 'rcards');
      result.candidates.forEach(function (c) {
        var card = node('article', null, cards, 'rcard'), head = node('header', null, card, 'rcard__head');
        node('h3', c.plate.comparison, head, 'tnum');
        var body = node('div', null, card, 'rcard__body');
        node('p', 'Raw: '+c.plate.raw+' · distance '+c.distance+' · similarity '+c.similarity.toFixed(3), body, 'tnum');
        node('p', c.plate.record.source_id+' / '+c.plate.record.relation+' · '+JSON.stringify(c.plate.record.key), body);
        node('p', 'Mapping '+c.plate.mapping_rule_id+' · '+c.plate.transform_chain.join(' → '), body);
        details(body, 'Matched query components and all '+c.anpr.length+' ANPR read records', c);
      });
      status.textContent = '✓ Current search returned. Review source coverage and candidate evidence.';
    } catch (error) { if (current === generation) status.textContent = '⚠ '+error.message; }
    finally { if (current === generation) busy(false); }
  });
  // Do not let back/forward cache preserve a transient photo after navigation.
  window.addEventListener('pagehide', reset);
})();
