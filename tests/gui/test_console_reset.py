"""A new image search must leave the typed search output reusable (SETU-0072)."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_reset_keeps_typed_output_for_the_next_search() -> None:
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    script = Path(__file__).resolve().parents[2] / 'src/gui/static/ocr.js'
    probe = r'''
const fs = require('fs');
const nodes = new Map();
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {dataset:{}, value:'old', hidden:false,
    children:['old result'], events:{}, removed:false,
    addEventListener(n, f) {this.events[n]=f},
    querySelectorAll() {return []},
    replaceChildren() {this.children=[]}, removeAttribute() {},
    remove() {this.removed=true}});
  return nodes.get(id);
}
const typed=element('typed'), preview=element('preview');
global.window = {addEventListener() {}, dispatchEvent() {}, SetuState:{set() {}}};
global.document = {getElementById:element,
 querySelector(s) {return s==='[data-ocr]' ? element('root') : typed},
 querySelectorAll(s) {return s.includes('typed-results') ? [typed] :
   s.includes('anpr-preview') ? [preview] : []}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
element('ocr-reset').events.click();
if (typed.removed || typed.children.length) throw Error('typed output removed or stale');
'''
    subprocess.run([node, '-e', probe, str(script)], check=True, capture_output=True, text=True)
