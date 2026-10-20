"""The phone menu must exclude the content it covers from keyboard navigation."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_open_phone_menu_makes_covered_content_inert() -> None:
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    script = Path(__file__).resolve().parents[2] / 'src/gui/static/navigation.js'
    probe = r'''
const fs=require('fs');
const classes={toggle(){}};
const main={inert:false};
const menu={expanded:'false',classList:classes,closest(){return rail},
 getAttribute(){return this.expanded},setAttribute(k,v){this.expanded=v},
 addEventListener(k,f){this.click=f},focus(){}};
const rail={classList:classes,addEventListener(){},querySelector(){return {focus(){}}}};
global.document={documentElement:{classList:classes},addEventListener(){},
 getElementById(){return main},querySelector(){return menu},querySelectorAll(){return []}};
global.window={addEventListener(){},matchMedia(){return {addEventListener(){}}}};
eval(fs.readFileSync(process.argv[1],'utf8'));
menu.click();if(!main.inert) throw Error('covered main still keyboard reachable');
menu.click();if(main.inert) throw Error('main remains inert after closing menu');
'''
    subprocess.run([node, '-e', probe, str(script)], check=True, capture_output=True, text=True)
