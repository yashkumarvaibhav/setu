/* Keep keyboard position across reviewed writes. Store element IDs only: no
   record values, credentials, CSRF tokens, images or drafts in browser storage. */
(function () {
  'use strict';
  var root = document.querySelector('[data-focus-workflow]');
  if (!root) return;
  var key = 'setu-workflow-focus', last = '';
  try {
    var saved = JSON.parse(sessionStorage.getItem(key) || 'null');
    if (saved && saved.workflow === root.dataset.focusWorkflow) {
      var error = root.querySelector('[role="alert"]');
      var target = error || document.getElementById(saved.id) || root.querySelector('h2, h1');
      if (target) {
        if (!target.id || error) target.setAttribute('tabindex', '-1');
        target.focus();
      }
    }
  } catch (ignore) { /* Storage may be disabled; forms still work. */ }
  root.addEventListener('focusin', function (event) {
    var field = event.target;
    if (field.id && /^(INPUT|SELECT|TEXTAREA)$/.test(field.tagName) && field.type !== 'hidden' && field.type !== 'password') last = field.id;
  });
  root.addEventListener('submit', function () {
    try { sessionStorage.setItem(key, JSON.stringify({workflow:root.dataset.focusWorkflow, id:last})); } catch (ignore) {}
  });
})();
