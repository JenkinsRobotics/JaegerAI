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


SECTIONS = ['Overview', 'Library', 'Plans', 'Board', 'Live runs', 'Jobs & review', 'Autonomy & grants', 'Routines', 'Inbox', 'Activity']
FIXTURES = {
    'projects': {'projects': [{'id': 'p1', 'name': 'Survey'}]},
    'projects/p1/plans': {'summary': {'plans': []}},
    'work/review': {'items': [], 'focus': [], 'coaching': {'style': 'adaptive', 'areas': [],
                                                        'instructions': '', 'reviewed_at': None}},
    'routines': {'routines': [{'routine_id': 'r1', 'name': 'Weekly recap', 'enabled': False}]},
    'live/tasks': {'running': [], 'recent': []},
    'workflows': {'workflows': []},
    'board': {'columns': {}},
    'autonomy/subagents': {'running_count': 0, 'subagents': []},
    'memory/goals': {'goals': [{'goal_id': 'g1', 'title': 'Field report', 'status': 'active', 'domain': 'Writing', 'priority': 1}]},
    'autonomy/board': {'items': [{'goal_id': 'g1', 'item_id': 't1', 'title': 'Check references',
                                 'state': 'working', 'holder': 'Reviewer'}]},
    'navigation/read': {'items': [{'id': 'a1', 'kind': 'file', 'label': 'Field report.md',
                                   'sessionId': 's1', 'sessionTitle': 'Writing', 'value': 'report.md',
                                   'timestamp': 1700000000000},
                                  {'id': 'a1', 'kind': 'file', 'label': 'Appendix.md',
                                   'sessionId': 's2', 'sessionTitle': 'Data', 'value': 'appendix.md',
                                   'timestamp': 1700000000000}]},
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
            if key == 'navigation/read' and request.post_data_json.get('params', {}).get('preview') == 'markdown':
                data = {'text': '# Sample report' if request.post_data_json['params']['sessionId'] == 's1' else '# Raw data'}
            route.fulfill(json={'ok': True, **data})
        else:
            route.continue_()

    page.route('**/*', respond)
    page.goto(url)
    page.set_default_timeout(4500)
    page.locator('.jg-nav-row[title="Artifacts"]').click()
    rail = page.get_by_role('navigation', name='Work navigation')
    toggle = page.get_by_role('button', name='Open work navigation')
    tabs = page.get_by_role('tablist', name='Open work')
    body = page.locator('.jg-artifacts .jg-work-body:visible')

    def visit(name):
        if not rail.is_visible():
            toggle.click()
        rail.get_by_role('button', name=name, exact=True).click()
        expect(body).to_have_attribute('aria-label', name)
        expect(body).not_to_contain_text('encountered an error')

    expect(rail).to_be_visible()
    expect(tabs).to_have_count(0)
    search = page.get_by_role('searchbox', name='Search artifacts')
    search.fill('references')
    expect(page.get_by_text('Check references', exact=True)).to_be_visible()
    expect(page.get_by_text('Field report.md', exact=True)).to_have_count(0)
    page.get_by_role('combobox', name='Show artifacts').select_option('knowledge')
    expect(page.get_by_text('No matching knowledge')).to_be_visible()
    visit('Board')
    expect(tabs).to_have_count(0)
    visit('Overview')
    expect(search).to_have_value('references')
    page.get_by_role('button', name='Clear filters').click()
    page.get_by_text('Appendix.md', exact=True).click()
    expect(body.get_by_text('Raw data', exact=True)).to_be_visible()
    visit('Overview')
    page.get_by_text('Field report.md', exact=True).click()
    expect(tabs.get_by_role('tab')).to_have_count(2)
    tabs.get_by_role('button', name='Close tab Appendix.md').click()
    expect(tabs.get_by_role('tab')).to_have_text(['Field report.md'])
    expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
    visit('Library')
    expect(tabs.get_by_role('tab').first).to_have_attribute('tabindex', '0')
    expect(tabs.get_by_role('tab').first).to_have_attribute('aria-selected', 'false')
    page.locator('.library-row-open').filter(has_text='Field report.md').click()
    expect(tabs.get_by_role('tab')).to_have_count(1)
    visit('Board')
    body.get_by_role('button', name='Check references', exact=True).click()
    expect(tabs.get_by_role('tab')).to_have_text(['Field report.md', 'Check references'])
    visit('Routines')
    body.get_by_role('button', name='Weekly recap').click()
    expect(tabs.get_by_role('tab', name='Weekly recap')).to_have_attribute('aria-selected', 'true')
    tabs.get_by_role('button', name='Close tab Weekly recap').click()
    visit('Plans')
    body.get_by_role('button', name='Survey').click()
    body.get_by_role('button', name='New Plan').click()
    draft = page.get_by_placeholder('Plan title')
    draft.fill('Map the river')
    tabs.get_by_role('tab', name='Survey').press('Home')
    expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
    tabs.get_by_role('tab', name='Survey').click()
    expect(draft).to_have_value('Map the river')
    page.locator('.jg-nav-row[title="Chats"]').click()
    expect(body).to_have_count(0)
    page.locator('.jg-nav-row[title="Artifacts"]').click()
    expect(draft).to_have_value('Map the river')
    tabs.get_by_role('button', name='Close tab Survey').click()
    expect(tabs.get_by_role('tab', name='Check references')).to_have_attribute('aria-selected', 'true')
    page.locator('.jg-nav-row[title="Chats"]').click()
    page.locator('.jg-nav-row[title="Artifacts"]').click()
    expect(tabs.get_by_role('tab')).to_have_count(2)
    for width in (1440, 1024, 900, 768, 565, 390, 320):
        page.set_viewport_size({'width': width, 'height': 844})
        page.wait_for_function('''() => {
            const host = document.querySelector('.jg-work-space')
            return (host.clientWidth >= 840) === !!host.querySelector('.jg-wb-session-col')
        }''')
        if width < 840:
            expect(toggle).to_be_visible()
        for name in SECTIONS:
            visit(name)
            expect(tabs.get_by_role('tab')).to_have_count(2)
            assert body.evaluate("el => el.clientWidth > 0 && document.documentElement.scrollWidth <= innerWidth + 2"), (width, name)
        tabs.get_by_role('tab', name='Field report.md').click()
        expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
        print(width, 'sidebar and open work reachable')
    tabs.get_by_role('button', name='Close tab Check references').click()
    tabs.get_by_role('button', name='Close tab Field report.md').click()
    expect(tabs).to_have_count(0)
    expect(body).to_have_attribute('aria-label', 'Library')
    toggle.click()
    page.keyboard.press('Escape')
    expect(rail).not_to_be_visible()
    visit('Board')
    expect(page.locator('.work-grid').first).to_be_visible()
    assert page.locator('.work-grid').first.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 1
    page.reload()
    expect(body).to_have_attribute('aria-label', 'Board')
    assert not errors, errors


with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(Path(sys.argv[1])))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch()
    check(browser.new_page(), f'http://127.0.0.1:{server.server_port}/')
    browser.close()
    server.shutdown()
