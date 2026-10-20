/* Shared icon + label states. Text is always inserted with textContent. */
(function () {
  'use strict';
  var paths = {
    success: 'M3 10l4 4 9-9', warning: 'M10 2 18 17H2z M10 7v4 M10 14v.1',
    danger: 'M5 5l10 10 M15 5 5 15', info: 'M10 8v6 M10 5v.1',
    progress: 'M10 5v5l3 2', neutral: 'M6 10h8', empty: 'M6 10h8',
    registered: 'M4 6h12v9H4z M7 10h6', unresolved: 'M6 6h8v8H6z',
    conflict: 'M5 17V3h9l-2 4 2 4H5', tied: 'M4 7h12 M4 13h12'
  };
  function set(target, tone, text) {
    target.replaceChildren();
    target.dataset.tone = tone;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    var attrs = {'class':'chip__icon', 'aria-hidden':'true', width:'18', height:'18',
      viewBox:'0 0 20 20', fill:'none', stroke:'currentColor', 'stroke-width':'1.75',
      'stroke-linecap':'round', 'stroke-linejoin':'round'};
    Object.keys(attrs).forEach(function (k) { svg.setAttribute(k, attrs[k]); });
    if (['info','progress','success','empty'].includes(tone)) {
      var circle = document.createElementNS(svg.namespaceURI, 'circle');
      circle.setAttribute('cx','10'); circle.setAttribute('cy','10'); circle.setAttribute('r','8'); svg.appendChild(circle);
    }
    var path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', paths[tone] || paths.info); svg.appendChild(path);
    var label = document.createElement('span'); label.className = 'chip__label'; label.textContent = text;
    target.appendChild(svg); target.appendChild(label);
    return target;
  }
  function node(parent, tone, text, tag, cls) {
    var target = document.createElement(tag || 'p');
    target.className = cls || 'console-state';
    parent.appendChild(target); return set(target, tone, text);
  }
  window.SetuState = {set:set, node:node};
})();
