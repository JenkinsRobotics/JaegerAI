"""Run the built Nexus UI with offline services and an ephemeral browser profile."""
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


class Static(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def smoke(page, url):
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    page.goto(url)
    page.set_default_timeout(4500)
    page.get_by_label("Home", exact=True).and_(page.locator(".jg-nav-row")).click()
    expect(page.locator(".jg-page-scroll")).not_to_be_empty()
    page.locator('.jg-nav-row[title="Chats"]').click()
    field = page.locator('.nx-chat-input:visible').first
    expect(field).to_be_visible()
    for w,h,k in [(390,844,345),(844,390,195),(440,640,351),(293,427,234)]:
        page.set_viewport_size({'width': w,'height': h})
        page.wait_for_timeout(300)
        # Offline fixture: enable local keystrokes only; never submit.
        field.evaluate("el => el.disabled = false")
        field.focus()
        assert field.evaluate('el => parseFloat(getComputedStyle(el).fontSize)') >= 16, (w, h)
        page.keyboard.type('typing')
        for height in (k,0):
            page.evaluate("""height => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',
                {detail:{height,visible:!!height}}))""",height)
            page.wait_for_timeout(260)
            if height:
                page.keyboard.type(' visible')
                expect(field).to_be_focused()
                assert field.input_value().endswith(' visible')
            box = field.bounding_box()
            print(w,height,box)
            assert box and box['y'] >= 0 and box['y']+box['height'] <= h-height+1
            assert abs(page.locator('.jg-shell').bounding_box()['height']-(h-height)) < 2
            if height and w == 293:
                retry = page.locator('.nx-chat-offline-retry:visible').first.bounding_box()
                dock = page.locator('.nx-chat-composer:visible').first.bounding_box()
                assert retry and dock and retry['y'] + retry['height'] <= dock['y'] + 1
                assert dock['y'] + dock['height'] <= h-height+1
        # Simulate WebKit reporting both a smaller viewport and a pan.
        page.evaluate("""k => {
            Object.defineProperties(visualViewport, {
                height: {configurable:true, value:innerHeight-k},
                offsetTop: {configurable:true, value:0}
            });
            window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard', {detail:{height:k,visible:true}}));
            visualViewport.dispatchEvent(new Event('resize'));
            Object.defineProperty(visualViewport,'offsetTop',{value:48});
            visualViewport.dispatchEvent(new Event('scroll'));
        }""", k)
        page.wait_for_timeout(260)
        shell = page.locator('.jg-shell').bounding_box()
        assert abs(shell['y']-48)<1 and abs(shell['height']-(h-k))<1, shell
        box = field.bounding_box()
        assert box['y']>=48 and box['y']+box['height']<=48+h-k+1, box
        page.evaluate("""() => {
            delete visualViewport.height; delete visualViewport.offsetTop;
            window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',{detail:{height:0,visible:false}}));
            visualViewport.dispatchEvent(new Event('resize'));
        }""")
        expect(page.locator('.jg-shell')).to_have_attribute('data-keyboard-open','false')
        # Some hosts resize the layout itself while also delivering the native frame.
        page.evaluate("k => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',{detail:{visible:true,height:k}}))",k)
        page.set_viewport_size({'width': w,'height': h-k})
        page.wait_for_timeout(300)
        shell = page.locator('.jg-shell').bounding_box()
        assert abs(shell['height']-(h-k)) < 2, (shell,h-k)
        page.set_viewport_size({'width': w,'height': h})
        page.evaluate("() => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',{detail:{visible:false,height:0}}))")
    assert not errors, errors


root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / 'dist'
with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(root))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = getattr(pw, sys.argv[2] if len(sys.argv)>2 else 'chromium').launch()
    page = browser.new_page(viewport={'width': 1440, 'height': 844})
    smoke(page, f'http://127.0.0.1:{server.server_port}/')
    browser.close()
    server.shutdown()
