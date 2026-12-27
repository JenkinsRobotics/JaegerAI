"""Run with Python Playwright + Chromium from a Nexus checkout."""
import subprocess
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
entry = '''
import {createRoot} from 'react-dom/client';
import {Transcript} from './src/chat/Transcript';
import './src/chat/chat.css';
const root=createRoot(document.getElementById('root'));
window.show=(sessionId,n=60)=>root.render(<Transcript state={{sessionId,rows:Array.from({length:n},(_,i)=>({id:String(i),kind:'message',role:'user',content:'Message '+i}))}} onRetry={()=>{}}/>);
show('long');
'''
failures = []
with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    js = Path(tmp)/'test.js'
    subprocess.run(['node_modules/.bin/esbuild','--loader=tsx','--jsx=automatic','--bundle',f'--outfile={js}'],cwd=root,input=entry,text=True,check=True)
    browser = pw.chromium.launch()
    for mobile in (False, True):
        page = browser.new_page(viewport=dict(width=390 if mobile else 1440,height=844 if mobile else 900),has_touch=mobile,is_mobile=mobile)
        page.on('pageerror',lambda err: failures.append(str(err)))
        page.set_content('<meta name="viewport" content="width=device-width"><div id="root" style="display:flex;height:80vh"></div>')
        page.add_style_tag(path=js.with_suffix('.css'))
        page.add_script_tag(path=js)
        page.wait_for_selector('[role=log]',timeout=3000)
        page.evaluate('window.el=document.querySelector("[role=log]");window.gap=()=>el.scrollHeight-el.clientHeight-el.scrollTop')
        button=page.locator('.nx-chat-jump')
        def check(label, expr, visible=False):
            page.wait_for_timeout(120)
            if not page.evaluate(expr) or button.is_visible()!=visible:
                failures.append((mobile,label,page.evaluate('[gap(),el.scrollTop]'),button.is_visible()))
        check('initial','gap()<2')
        page.evaluate('el.scrollTop=520')
        check('read','el.scrollTop===520',True)
        page.evaluate("show('short',1)")
        check('short','gap()<2')
        page.evaluate("el.dispatchEvent(new WheelEvent('wheel',{deltaY:-50,bubbles:true}))")
        check('no overflow','gap()<2')
        page.evaluate("show('long',0)")
        page.wait_for_timeout(80)
        page.evaluate("show('long')")
        check('restore','el.scrollTop===520',True)
        page.evaluate('el.scrollTop=640')
        check('read again','el.scrollTop===640',True)
        page.evaluate('''document.querySelector('[data-message-id="0"]').style.paddingTop='200px' ''')
        check('anchor','Math.abs(el.scrollTop-840)<2',True)
        (button.tap if mobile else button.click)(timeout=2000)
        check('jump','gap()<2')
        page.evaluate('''document.querySelector('[data-message-id="3"]').style.paddingTop='264px' ''')
        check('earlier expansion','gap()<2')
        page.evaluate("show('long',65)")
        check('new rows','gap()<2')
        page.evaluate("el.scrollTop=300")
        check('pause','el.scrollTop===300',True)
        page.evaluate("show('long',70)")
        check('paused append','el.scrollTop===300',True)
        page.evaluate("document.getElementById('root').style.height='55vh'")
        check('resize reading','el.scrollTop===300',True)
        (button.tap if mobile else button.click)(timeout=2000)
        page.evaluate("document.getElementById('root').style.height='45vh'")
        check('resize following','gap()<2')
        page.close()
    browser.close()
assert not failures, failures
print('Transcript scroll checks passed: desktop and touch')
