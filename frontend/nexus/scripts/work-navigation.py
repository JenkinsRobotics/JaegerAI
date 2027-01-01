"""Run against a built Nexus directory with Python Playwright and offline Gateway fixtures."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


class Static(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


TABS = ['Overview', 'Library', 'Plans', 'Board', 'Live runs', 'Routines', 'Inbox', 'Activity']
FIXTURES = {
    'routines': {'routines': []},
    'live/tasks': {'running': [], 'recent': []},
    'workflows': {'workflows': []},
    'board': {'columns': {}},
    'autonomy/subagents': {'running_count': 0, 'subagents': []},
    'memory/goals': {'goals': [{'goal_id': 'g1', 'title': 'Field report', 'status': 'active', 'domain': 'Writing', 'priority': 1}]},
    'autonomy/board': {'items': [{'goal_id': 'g1', 'item_id': 't1', 'title': 'Check references',
                                 'state': 'working', 'holder': 'Reviewer'}]},
    'navigation/read': {'items': [{'id': 'a1', 'kind': 'file', 'label': 'Field report.md',
                                   'sessionId': 's1', 'sessionTitle': 'Writing', 'value': 'report.md',
                                   'timestamp': 1700000000}]},
}


def check(page, url):
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))

    def respond(route):
        request = route.request
        if not request.url.startswith(url):
            route.abort()
        elif request.resource_type in ('fetch', 'xhr', 'eventsource'):
            key = urlsplit(request.url).path.removeprefix('/v1/')
            data = FIXTURES.get(key, {})
            if key == 'navigation/read' and request.post_data_json.get('id') == 'inbox':
                data = {'items': []}
            route.fulfill(json={'ok': True, **data})
        else:
            route.continue_()

    page.route('**/*', respond)
    page.goto(url)
    page.set_default_timeout(4500)
    page.locator('.jg-nav-row[title="Artifacts"]').click()
    bar = page.get_by_role('tablist', name='Artifacts sections')
    tabs = bar.get_by_role('tab')
    expect(tabs).to_have_text(TABS)
    expect(page.get_by_text('Field report.md', exact=True)).to_be_visible()
    search = page.get_by_role('searchbox', name='Search artifacts')
    search.fill('references')
    expect(page.get_by_text('Check references', exact=True)).to_be_visible()
    expect(page.get_by_text('Field report.md', exact=True)).to_have_count(0)
    page.get_by_role('combobox', name='Show artifacts').select_option('knowledge')
    expect(page.get_by_text('No matching knowledge')).to_be_visible()
    bar.get_by_role('tab', name='Board').click()
    expect(page.get_by_role('combobox', name='Board view')).to_be_visible()
    expect(page.locator('.jg-work-shell [role=tablist]')).to_have_count(1)
    page.keyboard.press('Home')
    expect(search).to_have_value('references')
    page.get_by_role('button', name='Clear filters').click()
    expect(page.get_by_text('Field report.md', exact=True)).to_be_visible()
    page.get_by_text('Field report.md', exact=True).click()
    expect(page.get_by_role('searchbox', name='Search library')).to_have_value('Field report.md')
    tabs.first.click()
    for width in (1440, 1024, 900, 768, 565, 390, 320):
        page.set_viewport_size({'width': width, 'height': 844})
        for i, label in enumerate(TABS):
            tabs.nth(i).click()
            expect(tabs.nth(i)).to_have_attribute('aria-selected', 'true')
            panel = page.get_by_role('tabpanel', name=label, exact=True)
            expect(panel).not_to_be_empty()
            expect(panel).not_to_contain_text('encountered an error')
            assert tabs.nth(i).evaluate("""el => {
                const r = el.getBoundingClientRect(), b = el.parentElement.getBoundingClientRect();
                return r.left >= b.left - 1 && r.right <= b.right + 1
                    && document.documentElement.scrollWidth <= innerWidth + 2;
            }"""), (width, label)
        tabs.last.press('ArrowRight')
        expect(tabs.first).to_be_focused()
        print(width, 'all views reachable')
    page.get_by_role('combobox', name='All artifact views').select_option('board')
    expect(page.locator('.work-grid').first).to_be_visible()
    assert page.locator('.work-grid').first.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 1
    page.reload()
    expect(bar.get_by_role('tab', name='Board')).to_have_attribute('aria-selected', 'true')
    assert not errors, errors


with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(Path(sys.argv[1])))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch()
    check(browser.new_page(), f'http://127.0.0.1:{server.server_port}/')
    browser.close()
    server.shutdown()
