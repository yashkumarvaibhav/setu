"""A completed asynchronous search returns keyboard focus to its trigger."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_failed_search_restores_its_keyboard_trigger() -> None:
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    script = Path(__file__).resolve().parents[2] / 'src/gui/static/match_results.js'
    probe = r'''
const fs=require('fs');
const body={};
const button={focus(){document.activeElement=this},
 set disabled(v){if(v) document.activeElement=body}};
const output={replaceChildren(){}};
const form={dataset:{csrf:'test'},
 querySelector(s){return s.includes('button') ? button : {value:'ZZ0AAA0001'}},
 addEventListener(n,f){this.submit=f}};
global.document={body,activeElement:button,querySelectorAll(){return []},
 querySelector(s){return s==='[data-match-form]' ? form : output}};
global.window={SetuState:{node(){}}};
global.fetch=async()=>{throw Error('source refused request')};
eval(fs.readFileSync(process.argv[1],'utf8'));
(async()=>{await form.submit({preventDefault(){}});
 if(document.activeElement!==button) throw Error('keyboard focus lost after search');})();
'''
    subprocess.run([node, '-e', probe, str(script)], check=True, capture_output=True, text=True)
