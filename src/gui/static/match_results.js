/* Native evidence is shared once. Paging and expansion never fetch a source. */
(function () {
  'use strict';
  var sources = ['rto','anpr','insurance','theft','morth'];
  function node(tag, text, parent, cls) {
    var e = document.createElement(tag);
    if (text !== null) e.textContent = text;
    if (cls) e.className = cls;
    if (parent) parent.appendChild(e);
    return e;
  }
  function details(parent, title, value) {
    var d = node('details', null, parent);
    node('summary', title, d);
    d.addEventListener('toggle', function () {
      if (d.open && !d.querySelector('pre')) node('pre', JSON.stringify(value, null, 2), d, 'evidence-json');
      if (!d.open && d.querySelector('pre')) d.querySelector('pre').remove();
    });
    return d;
  }
  function context() {
    var result = {};
    ['make','model','colour','body','jurisdiction'].forEach(function (field) {
      var input = document.getElementById('context-'+field);
      if (input && input.value.trim()) result[field] = input.value.trim();
    });
    return result;
  }
  function chips(parent, result, counts) {
    var row = node('div', null, parent, 'match-chips');
    sources.forEach(function (source) {
      var report = result.sources.find(function (s) { return s.source_id === source; });
      var state = report ? report.state : 'no-response';
      var tone = state === 'no-response' ? 'danger' : state === 'incomplete' ? 'warning' : state === 'empty' ? 'empty' : 'success';
      var text = source.toUpperCase()+' · '+(state === 'empty' ? 'answered, nothing found' : state === 'incomplete' ? 'row cap exceeded' : state.replaceAll('-', ' '));
      if (counts) text += state === 'no-response' ? ' · count unknown' : ' · '+(counts[source] || 0)+' matching records'+(state === 'incomplete' ? ' (partial)' : '');
      var chip = window.SetuState.node(row, tone, text, 'span', 'chip chip--status');
      chip.dataset.status = state === 'no-response' ? 'offline' : state === 'incomplete' ? 'degraded' : state === 'empty' ? 'neutral' : 'healthy';
    });
  }
  function pager(parent, values, size, renderItem, metric) {
    var controls = node('div', null, parent, 'toolbar');
    var previous = node('button', 'Previous page', controls, 'btn btn--ghost');
    var label = node('span', '', controls, 'tnum');
    var next = node('button', 'Next page', controls, 'btn btn--ghost');
    previous.type = next.type = 'button';
    var list = node('div', null, parent, 'rcards');
    var page = 0;
    function paint() {
      var start = performance.now();
      list.replaceChildren();
      values.slice(page*size,(page+1)*size).forEach(function (v) { renderItem(list,v); });
      previous.disabled = page === 0; next.disabled = (page+1)*size >= values.length;
      label.textContent = values.length ? (page*size+1)+'–'+Math.min((page+1)*size,values.length)+' of '+values.length : '0 records';
      if (metric) {
        metric.renderMs = performance.now()-start;
        metric.page = page+1;
        metric.visibleCards = list.childElementCount;
      }
    }
    previous.addEventListener('click', function () { page--; paint(); if (previous.disabled) next.focus(); });
    next.addEventListener('click', function () { page++; paint(); if (next.disabled) previous.focus(); });
    paint();
  }
  function recordCard(parent, evidence, score) {
    var plate = evidence.plate, record = plate.record;
    var card = node('article', null, parent, 'rcard');
    var head = node('header', null, card, 'rcard__head');
    node('h3', plate.raw, head, 'tnum');
    var body = node('div', null, card, 'rcard__body');
    node('p', record.source_id.toUpperCase()+' / '+record.relation+' · '+JSON.stringify(record.key), body, 'tnum');
    node('p', 'Comparison '+plate.comparison+' · similarity '+score.similarity.toFixed(3)+
      (score.distance === null ? '' : ' · distance '+score.distance), body, 'tnum');
    details(body, 'Native values, supporting rows, mapping, transforms and score components', {evidence:evidence,score:score});
    if (record.source_id === 'anpr') {
      var edit = node('a', 'Open ANPR read / image', body, 'btn btn--ghost');
      edit.href = '/match?read_id='+encodeURIComponent(record.key.read_id);
    }
  }
  /* Forward: registered vehicles are their own first group; unresolved native records
     follow as a separate group. Order inside each group is the payload's rank order. */
  function groups(result) {
    if (result.direction === 'reverse') return [{kind:'record', title:'Matching native records', candidates:result.candidates}];
    var vehicles = result.candidates.filter(function (c) { return c.identity_kind === 'vehicle'; });
    var unresolved = result.candidates.filter(function (c) { return c.identity_kind !== 'vehicle'; });
    return [
      {kind:'vehicle', title:'Registered vehicles · '+vehicles.length+' RTO anchor'+(vehicles.length === 1 ? '' : 's'), candidates:vehicles},
      {kind:'unresolved', title:'Unresolved native records · '+unresolved.length+' · identity not established', candidates:unresolved}
    ].filter(function (g) { return g.candidates.length; });
  }
  function render(out, result) {
    var start = performance.now();
    var metric = {direction:result.direction, candidates:result.candidates.length, page:1};
    window.setuMatchMetrics = metric;
    out.replaceChildren();
    window.SetuState.node(out, result.complete ? 'success' : 'warning', result.message, 'h2');
    var vehicles = result.candidates.filter(function (c) { return c.identity_kind === 'vehicle'; }).length;
    var links = result.record_sets.reduce(function (n, s) { return n+s.total; }, 0);
    node('p', (result.direction === 'reverse' ? result.candidates.length+' matching native records' : result.candidates.length+' candidates · '+vehicles+' registered vehicles · '+links+' evidence links')+' · '+Math.round(result.elapsed_ms)+' ms · '+result.config.version, out, 'tnum');
    node('p', 'Similarity and rank are uncalibrated. Ties and unresolved records require review. Search does not file a case.', out);
    var counts = null;
    if (result.direction === 'reverse') {
      counts = {}; result.candidates.forEach(function (c) { var s = c.plate.record.source_id; counts[s] = (counts[s] || 0)+1; });
    }
    chips(out,result,counts);
    details(out,'Configuration, inputs, context, completeness and retrieval trace', {
      config:result.config,scoring:result.scoring,inputs:result.inputs,raw_inputs:result.raw_inputs,
      input_groups:result.input_groups,query_context:result.query_context,sources:result.sources,retrieval:result.retrieval});
    result.sources.forEach(function (s) {
      if (s.snapshot) node('p', s.source_id.toUpperCase()+' · '+s.snapshot.rows_returned+'/'+s.snapshot.cap+
        ' rows · observed '+s.snapshot.observed_at+' · digest '+s.snapshot.digest, out, 'tnum match-meta');
      if (s.state === 'incomplete') window.SetuState.node(out, 'warning', 'Results incomplete: source row cap exceeded · '+s.source_id+
        ' · cap '+s.snapshot.cap+' · returned '+s.snapshot.rows_returned);
    });
    (result.input_groups || []).filter(function (g) { return g.inputs.some(function (i) { return i.origin === 'ocr'; }); }).forEach(function (g) {
      node('p', g.count+' of '+g.total+' selected OCR variants read '+g.text, out, 'tnum');
    });
    if (!result.candidates.length) window.SetuState.node(out, result.complete ? 'empty' : 'warning', result.complete ? 'No threshold matches in the answered snapshots.' : 'No threshold matches in returned data; source coverage is incomplete.');
    groups(result).forEach(function (group) {
    var section = node('section', null, out, 'match-group');
    section.dataset.group = group.kind;
    if (result.direction !== 'reverse') node('h3', group.title, section, 'tnum');
    pager(section,group.candidates,12,function (parent,c) {
      if (result.direction === 'reverse') {
        recordCard(parent,result.record_pool[c.record_id],c);
        var last = parent.lastElementChild;
        node('p', 'Context: '+c.context_agreements.join(', ')+' agreements · '+c.context_conflicts.join(', ')+' conflicts · '+c.context_missing.join(', ')+' missing',last);
        details(last,'Context scores, independent origins and missingness',c.context_evidence);
        return;
      }
      var card = node('article',null,parent,'rcard'), head = node('header',null,card,'rcard__head');
      node('h3',c.plate.comparison,head,'tnum');
      var body = node('div',null,card,'rcard__body');
      node('p', c.plate.record.source_id.toUpperCase()+' / '+c.plate.record.relation+' · '+JSON.stringify(c.plate.record.key),body,'tnum');
      window.SetuState.node(body, c.identity_kind === 'vehicle' ? 'registered' : 'unresolved', c.identity_kind === 'vehicle' ? 'Registered vehicle · RTO anchor' : 'Unresolved native record · identity not established');
      node('p','Raw '+c.plate.raw+' · plate '+c.similarity.toFixed(3)+' · rank '+c.rank_score.toFixed(3),body,'tnum');
      var tied = group.candidates.some(function (other) { return other !== c && Math.abs(other.rank_score-c.rank_score) < 1e-12; });
      if (tied) window.SetuState.node(body,'tied','Ambiguous: tied rank; review alternatives');
      node('p','Context: '+(c.context_agreements.join(', ') || 'no agreements')+' · conflicts: '+
        (c.context_conflicts.join(', ') || 'none observed')+' · missing: '+c.context_missing.join(', '),body);
      details(body,'Plate and context components, origins, conflicts and native evidence',c);
      var set = c.record_set === null ? null : result.record_sets[c.record_set];
      if (set) {
        chips(body,result,set.source_counts);
        var d = node('details',null,body), summary = node('summary','Expand '+set.total+' noisy records from this response',d);
        var holder = node('div',null,d); summary.className = 'tnum';
        d.addEventListener('toggle',function () {
          if (!d.open) { holder.replaceChildren(); return; }
          if (holder.childElementCount) return;
          var entries = [];
          set.groups.forEach(function (g) { g.record_ids.forEach(function (id) { entries.push({id:id,score:g}); }); });
          pager(holder,entries,50,function (parent,e) { recordCard(parent,result.record_pool[e.id],e.score); });
        });
      }
      var foot = node('footer',null,card,'rcard__foot');
      var reverse = node('a','Show noisy records',foot,'btn btn--ghost');
      reverse.href = '/match/records?plate='+encodeURIComponent(c.plate.comparison);
      if (c.identity_kind === 'vehicle') {
        var open = node('a','Select vehicle — open 360',foot,'btn btn--ghost');
        open.href = '/vehicle/'+encodeURIComponent(c.plate.comparison);
      }
    },group.kind === 'unresolved' ? null : metric);
    });
    metric.totalRenderMs = performance.now()-start;
    metric.domNodes = out.querySelectorAll('*').length;
    out.dataset.renderMs = metric.totalRenderMs.toFixed(3);
  }
  window.SetuMatches = {render:render,context:context,groups:groups};
  document.querySelectorAll('[data-match-payload]').forEach(function (script) {
    var out = script.parentElement, start = performance.now(), result = JSON.parse(script.textContent);
    var parse = performance.now()-start;
    render(out,result); window.setuMatchMetrics.parseMs = parse;
  });
  var form = document.querySelector('[data-match-form]');
  var requestVersion = 0;
  if (form) window.addEventListener('setu:reset-search', function () {
    requestVersion++;
    form.querySelector('button[type="submit"]').disabled = false;
  });
  if (form) form.addEventListener('submit',async function (event) {
    event.preventDefault(); var button = form.querySelector('button[type="submit"]');
    var version = ++requestVersion;
    var restoreFocus = document.activeElement === button;
    button.disabled = true;
    var out = document.querySelector('[data-match-results]');
    out.replaceChildren(); window.SetuState.node(out,'progress','Reading current snapshots from all five registries…');
    try {
      var start = performance.now();
      var response = await fetch('/match/query',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({csrf:form.dataset.csrf,plate:form.querySelector('[name="plate"]').value,
          reverse:form.dataset.reverse === 'true',context:context()})});
      var raw = await response.text(), received = performance.now();
      if (version !== requestVersion) return;
      var result = JSON.parse(raw), parsed = performance.now();
      if (!response.ok) throw new Error(result.detail || 'Search unavailable');
      render(out,result);
      Object.assign(window.setuMatchMetrics,{responseBytes:new TextEncoder().encode(raw).length,
        requestMs:received-start,parseMs:parsed-received});
    } catch (error) { if (version === requestVersion) { out.replaceChildren(); window.SetuState.node(out,'warning',error.message+'. Coverage is unknown; refresh to try again.'); } }
    finally { if (version === requestVersion) { button.disabled = false; if (restoreFocus) button.focus(); } }
  });
})();
