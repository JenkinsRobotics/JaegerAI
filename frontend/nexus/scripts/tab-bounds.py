"""Run the built Nexus UI with offline services and an ephemeral browser profile."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import sys
from playwright.sync_api import sync_playwright, expect


class Static(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def smoke(page, url, width):
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    page.goto(url)
    page.set_default_timeout(4500)
    page.get_by_label("Home", exact=True).and_(page.locator(".jg-nav-row")).click()
    expect(page.locator(".jg-page-scroll")).not_to_be_empty()
    for name in ('Home', 'Chats', 'Agents', 'Work', 'Library', 'Automations', 'Extensions', 'Settings'):
        page.set_viewport_size({'width': width, 'height': 844})
        nav = page.locator(f'.jg-nav-row[aria-label="{name}"]').first
        if nav.get_attribute('aria-current') != 'page':
            nav.click()
        expect(nav).to_have_attribute('aria-current', 'page')
        expect(page.locator('.jg-main')).not_to_be_empty()
        for w, h in [(320, 640), (600, 530), (844, 390), (390, 844), (1024, 768), (width, 844)]:
            page.set_viewport_size({'width': w, 'height': h})
            page.wait_for_timeout(250)
            if w == 320 and name != "Settings":
                expect(page.get_by_role("button", name="Open menu", exact=True).first).to_be_visible()
            bad = page.evaluate("""() => Array.from(document.querySelectorAll(
                'html, .jg-shell, .jg-main, .jg-page-scroll, .jg-main .jg-tab-bar'
            )).filter(el => {
                const r = el.getBoundingClientRect();
                return el.clientWidth && (el.scrollWidth > el.clientWidth + 1 ||
                    r.left < -1 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1);
            }).map(el => [el.className, el.clientWidth, el.scrollWidth])""")
            assert not bad, (name, w, h, bad)
        print(name, 'passed 6 viewport sizes')
    assert not errors, errors


root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / 'dist'
with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(root))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={'width': 1440, 'height': 844})
    smoke(page, f'http://127.0.0.1:{server.server_port}/', 1440)
    browser.close()
    server.shutdown()
