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
    tabs = page.locator('.jg-mobile-tab')
    rail = page.locator('.jg-nav-row')
    if width == 390:
        expect(tabs).to_have_text(['Chats', 'Work', 'Home', 'Inbox', 'More'])
        tabs.nth(2).click()
        tabs.last.click()
        page.get_by_text('Phone tabs', exact=True).click()
        page.get_by_label('Phone tab 1', exact=True).select_option('agents')
        page.reload()
        expect(tabs.first).to_have_text('Agents')
        tabs.nth(2).click()
    else:
        rail.and_(page.get_by_label('Home', exact=True)).click()
    expect(page.locator('.jg-page-scroll')).not_to_be_empty()
    for name in ['Home', 'Robotics', 'Studio', 'Developer']:
        if name != 'Home':
            if width == 390:
                tabs.last.click()
            page.locator('.jg-nav-row[title="Market"]').click()
            page.get_by_role('button', name=f'Open {name}', exact=True).click()
        view = page.locator('.jg-page-scroll')
        expect(view).to_be_visible()
        expect(view).not_to_contain_text('Loading workspace…')
        assert view.inner_text().strip(), name
        overflow = page.evaluate('document.documentElement.scrollWidth-innerWidth')
        assert overflow <= 0, (width, name, overflow)
        print(width, name, view.inner_text()[:55], overflow)
    assert not errors, errors


root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / 'dist'
with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(root))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch()
    for width in (1440, 1024, 390):
        page = browser.new_page(viewport={'width':width,'height':844}, has_touch=width==390, is_mobile=width==390)
        smoke(page, f'http://127.0.0.1:{server.server_port}/', width)
        page.close()
    browser.close()
    server.shutdown()
