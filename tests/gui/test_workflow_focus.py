"""Server navigation must preserve a keyboard user's place, without saving drafts."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_workflow_focus_returns_to_field_or_current_error() -> None:
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    script = Path(__file__).resolve().parents[2] / 'src/gui/static/workflow_focus.js'
    probe = r'''
const fs = require('fs');
const source = fs.readFileSync(process.argv[1], 'utf8');
for (const hasError of [false, true]) {
  const field={id:'v-colour_seen', focus(){this.focused=true}};
  const error={setAttribute(){}, focus(){this.focused=true}};
  const root={dataset:{focusWorkflow:'data'},
    querySelector(s){return s.includes('alert') && hasError ? error : null},
    addEventListener(){}};
  global.document={querySelector(){return root}, getElementById(){return field},
    addEventListener(){}};
  global.window={addEventListener(){}};
  global.sessionStorage={getItem(){return JSON.stringify({workflow:'data',id:field.id})},
    setItem(){throw Error('restoration must not store record values')}, removeItem(){}};
  eval(source);
  if (hasError ? !error.focused : !field.focused) throw Error('focus lost after navigation');
}
'''
    subprocess.run([node, '-e', probe, str(script)], check=True, capture_output=True, text=True)
