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
window.scenario=live=>root.render(<Transcript state={{sessionId:'long',rows:[...Array.from({length:100},(_,i)=>({id:String(i),kind:'message',role:'user',content:'Message '+i})),{kind:'message',role:'assistant',id:'answer',content:'A long response. '.repeat(1000)}],pending:live?{requestId:'live',answer:'Writing',reasoning:'',tools:[]}:null}} onRetry={()=>{}}/>);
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
        page.evaluate('window.el=document.querySelector("[role=log]");window.readAt=y=>{el.dispatchEvent(new WheelEvent("wheel",{deltaY:-50,bubbles:true}));el.scrollTop=y};window.gap=()=>el.scrollHeight-el.clientHeight-el.scrollTop')
        button=page.locator('.nx-chat-jump')
        def check(label, expr, visible=False):
            page.wait_for_timeout(220)
            if not page.evaluate(expr) or button.is_visible()!=visible:
                failures.append((mobile,label,page.evaluate('[gap(),el.scrollTop]'),button.is_visible()))
        check('initial','gap()<2')
        page.evaluate('readAt(520)')
        check('read','el.scrollTop===520',True)
        page.evaluate("show('short',1)")
        check('short','gap()<2')
        page.evaluate("el.dispatchEvent(new WheelEvent('wheel',{deltaY:-50,bubbles:true}))")
        check('no overflow','gap()<2')
        page.evaluate("show('long',0)")
        page.wait_for_timeout(80)
        page.evaluate("show('long')")
        check('restore','el.scrollTop===520',True)
        page.evaluate('readAt(640)')
        check('read again','el.scrollTop===640',True)
        page.evaluate('''document.querySelector('[data-message-id="0"]').style.paddingTop='200px' ''')
        check('anchor','Math.abs(el.scrollTop-840)<2',True)
        (button.tap if mobile else button.click)(timeout=2000)
        check('jump','gap()<2')
        page.evaluate('''document.querySelector('[data-message-id="3"]').style.paddingTop='264px' ''')
        check('earlier expansion','gap()<2')
        page.evaluate("show('long',65)")
        check('new rows','gap()<2')
        page.evaluate("readAt(300)")
        check('pause','el.scrollTop===300',True)
        page.evaluate("show('long',70)")
        check('paused append','el.scrollTop===300',True)
        page.evaluate("document.getElementById('root').style.height='55vh'")
        check('resize reading','el.scrollTop===300',True)
        (button.tap if mobile else button.click)(timeout=2000)
        page.evaluate("document.getElementById('root').style.height='45vh'")
        check('resize following','gap()<2')
        press = button.tap if mobile else button.click
        page.evaluate("readAt(300)")
        check('short label', "document.querySelector('.nx-chat-jump').innerText.trim()==='Jump to bottom'", True)
        page.evaluate("show('long',100)")
        page.wait_for_timeout(150)
        assert button.inner_text().strip() == 'Jump to first unread'
        press(timeout=2000)
        check('unread', "Math.abs(el.querySelector('[data-message-id=\"70\"]').getBoundingClientRect().top-el.getBoundingClientRect().top)<2", True)
        assert button.inner_text().strip() == 'Jump to bottom'
        press(timeout=2000)
        check('second press','gap()<2')
        page.evaluate('readAt(300)')
        check('paused','gap()>2',True)
        page.evaluate('scenario(false)')
        page.wait_for_timeout(150)
        assert button.inner_text().strip() == 'Read latest reply'
        press(timeout=2000)
        check('reply start', "Math.abs(el.querySelector('.nx-chat-row-assistant').getBoundingClientRect().top-el.getBoundingClientRect().top)<2",True)
        assert button.inner_text().strip() == 'Jump to bottom'
        page.evaluate('scenario(true)')
        page.wait_for_timeout(150)
        assert button.inner_text().strip() == 'Follow live reply'
        press(timeout=2000)
        check('live','gap()<2')
        # Collapsing then restoring a card before paint clamps scrollTop without a net resize.
        page.evaluate("const a=el.querySelector('.nx-chat-row-assistant'); a.style.display='none'; void el.scrollHeight; a.style.display=''; void el.scrollHeight")
        check('transient collapse while following','gap()<2')
        if mobile:
            touch=page.context.new_cdp_session(page)
            for kind,y in [('touchStart',90),('touchMove',130),('touchMove',190),('touchEnd',0)]:
                touch.send('Input.dispatchTouchEvent',dict(type=kind,touchPoints=[dict(x=150,y=y)] if y else []))
        else:
            page.mouse.move(150,150)
            page.mouse.wheel(0,-350)
        check('manual scroll after recovery','gap()>20',True)
        page.evaluate("show('memory');")
        page.wait_for_timeout(100)
        page.evaluate('readAt(400)')
        check('reading memory','el.scrollTop===400',True)
        page.evaluate("show('memory',1)")
        check('clamped','gap()<2')
        page.evaluate("show('memory',100)")
        check('regrown','gap()<2')
        page.evaluate("show('short',1)")
        page.wait_for_timeout(80)
        page.evaluate("show('memory',100)")
        check('remember latest','gap()<2')
        page.close()
    browser.close()
assert not failures, failures
print('Transcript scroll checks passed: desktop and touch')
