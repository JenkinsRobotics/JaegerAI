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


SECTIONS = {
    'Work': ['Needs you', 'Tasks', 'Running now', 'Projects', 'Plans', 'Dependencies', 'Failures & retries',
             'Jobs & review', 'Autonomy & grants', 'Activity'],
    'Library': ['Recent', 'Starred', 'All items', 'Filter by type', 'Version history', 'Sources', 'Saved searches'],
    'Automations': ['Schedules', 'Paused', 'Event triggers', 'Run history', 'Webhooks', 'Retry rules', 'Missed runs', 'Upcoming'],
}
CHAT = {'session_id': 's1', 'title': 'Field survey', 'updated_at': 1700000000}
FIXTURES = {
    'sessions': {'sessions': [CHAT], 'session': CHAT},
    'sessions/s1/jobs': {'jobs': []},
    'sessions/s1': {'session': CHAT, 'messages': []},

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
    expect(page.locator("#nx-flight")).to_have_count(0)
    page.set_default_timeout(4500)
    primary = page.get_by_role('navigation', name='Primary navigation')
    expected = ['Home', 'Chats', 'Agents', 'Work', 'Library', 'Automations', 'Extensions']
    expect(primary.get_by_role('button')).to_have_text(expected)
    rail = page.locator('.jg-work-sections:visible').first
    toggle = page.locator('.jg-work-header .nx-open-rail[aria-expanded]:visible')
    tabs = page.get_by_role('tablist', name='Open work')
    body = page.locator('.jg-artifacts .jg-work-body:visible')

    def enter(title):
        row = page.locator(f'.jg-sidebar button[title="{title}"]')
        if row.get_attribute('aria-current') != 'page':
            if page.viewport_size['width'] < 600:
                page.get_by_role('button', name='Open menu', exact=True).click()
            row.click()
            expect(row).to_have_attribute('aria-current', 'page')

    def visit(name):
        enter(next(dest for dest, rows in SECTIONS.items() if name in rows))
        if not rail.is_visible():
            toggle.click()
        rail.get_by_role('button', name=name, exact=True).click()
        expect(body).to_have_attribute('aria-label', name)
        expect(body).not_to_contain_text('encountered an error')

    mode = page.locator('.jg-sidebar-footer .jg-mode-picker')
    expect(mode.get_by_text('Simple')).to_have_attribute('aria-pressed', 'true')
    for title, advanced in zip(expected, ['Devices & status', 'This conversation', 'Agent controls',
                                           'Execution details', 'File details', 'Advanced controls', 'Developer tools']):
        enter(title)
        expect(page.get_by_text(advanced, exact=True)).not_to_be_visible()
        page.mouse.move(0, 0)
        if title == 'Library':
            expect(page.locator('.library-row-open').first).to_be_visible()
        if title == 'Work':
            expect(body.get_by_text('Check references')).to_be_visible()
        if len(sys.argv) > 2:
            page.screenshot(path=str(Path(sys.argv[2]) / (title.lower() + '-simple.png')))
        mode.get_by_text('Advanced').click()
        expect(page.get_by_text(advanced, exact=True)).to_be_visible()
        expect(tabs).to_have_count(0)
        if len(sys.argv) > 2:
            page.screenshot(path=str(Path(sys.argv[2]) / (title.lower() + '-advanced.png')))
        mode.get_by_text('Simple').click()
        expect(page.get_by_text(advanced, exact=True)).not_to_be_visible()
    enter('Work')
    page.get_by_role('button', name='New task', exact=True).click()
    task = page.get_by_role('textbox', name='Add task to live queue')
    expect(task).to_be_focused()
    task.fill('Map the river')
    mode.get_by_text('Advanced').click()
    expect(task).to_have_value('Map the river')
    page.get_by_role('button', name='Search work shortcuts').click()
    shortcut = page.get_by_role('searchbox', name='Search work shortcuts')
    shortcut.fill('fail')
    expect(rail.get_by_text('Failures & retries')).to_be_visible()
    expect(rail.get_by_text('Tasks')).not_to_be_visible()
    shortcut.press('Escape')
    expect(rail.get_by_text('Tasks')).to_be_visible()
    enter('Agents')
    page.get_by_role('button', name='Add teammate', exact=True).click()
    expect(page.get_by_role('region', name='Create Teammate')).to_be_visible()
    enter('Automations')
    page.locator('.nx-rail-new-main:visible').click()
    expect(page.get_by_role('dialog', name='New routine')).to_be_visible()
    page.get_by_role('button', name='Blank routine').click()
    page.get_by_role('button', name='Cancel', exact=True).click()
    enter('Library')
    page.once('dialog', lambda prompt: prompt.accept('Survey notes'))
    page.get_by_role('button', name='New collection').click()
    expect(rail.get_by_text('Survey notes')).to_be_visible()
    page.reload()
    expect(mode.get_by_text('Advanced')).to_have_attribute('aria-pressed', 'true')
    expect(rail.get_by_text('Survey notes')).to_be_visible()
    visit('Sources')
    expect(rail).to_be_visible()
    expect(tabs).to_have_count(0)
    search = page.get_by_role('searchbox', name='Search artifacts')
    search.fill('references')
    expect(page.get_by_text('Check references', exact=True)).to_be_visible()
    expect(page.get_by_text('Field report.md', exact=True)).to_have_count(0)
    page.get_by_role('combobox', name='Show artifacts').select_option('knowledge')
    expect(page.get_by_text('No matching knowledge')).to_be_visible()
    visit('Tasks')
    expect(tabs).to_have_count(0)
    visit('Sources')
    expect(search).to_have_value('references')
    page.get_by_role('button', name='Clear filters').click()
    page.get_by_text('Appendix.md', exact=True).click()
    expect(body.get_by_text('Raw data', exact=True)).to_be_visible()
    visit('Sources')
    page.get_by_text('Field report.md', exact=True).click()
    expect(tabs.get_by_role('tab')).to_have_count(2)
    tabs.get_by_role('button', name='Close tab Appendix.md').click()
    expect(tabs.get_by_role('tab')).to_have_text(['Field report.md'])
    expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
    page.get_by_role('button', name='Pin to sidebar').click()
    enter('Chats')
    page.get_by_role('navigation', name='Pinned').get_by_text('Field report.md').click()
    expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
    page.get_by_role('button', name='Unpin from sidebar').click()
    body.get_by_role('button', name='+ Starred').click()
    body.get_by_role('button', name='+ Survey notes').click()
    visit('Starred')
    expect(body.locator('.library-row-open')).to_have_count(1)
    rail.get_by_text('Survey notes').click()
    expect(body.locator('.library-row-open')).to_have_count(1)
    visit('Recent')
    expect(tabs.get_by_role('tab').first).to_have_attribute('tabindex', '0')
    expect(tabs.get_by_role('tab').first).to_have_attribute('aria-selected', 'false')
    page.locator('.library-row-open').filter(has_text='Field report.md').click()
    expect(tabs.get_by_role('tab')).to_have_count(1)
    visit('Tasks')
    body.get_by_role('button', name='Check references', exact=True).click()
    expect(tabs.get_by_role('tab')).to_have_text(['Field report.md', 'Check references'])
    visit('Paused')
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
    enter('Work')
    expect(draft).to_have_value('Map the river')
    tabs.get_by_role('button', name='Close tab Survey').click()
    expect(tabs.get_by_role('tab', name='Check references')).to_have_attribute('aria-selected', 'true')
    page.locator('.jg-nav-row[title="Chats"]').click()
    enter('Work')
    expect(tabs.get_by_role('tab')).to_have_count(2)
    for width in (1440, 1024, 900, 768, 565, 390, 320):
        page.set_viewport_size({'width': width, 'height': 844})
        page.wait_for_function('''() => {
            const host = document.querySelector('.jg-work-space')
            return (host.clientWidth >= 840) === !!host.querySelector('.jg-wb-session-col')
        }''')
        if width < 840:
            expect(toggle).to_be_visible()
        for name in (row for rows in SECTIONS.values() for row in rows):
            visit(name)
            expect(tabs.get_by_role('tab')).to_have_count(2)
            assert body.evaluate("el => el.clientWidth > 0 && document.documentElement.scrollWidth <= innerWidth + 2"), (width, name)
        tabs.get_by_role('tab', name='Field report.md').click()
        expect(body.get_by_text('Sample report', exact=True)).to_be_visible()
        print(width, 'sidebar and open work reachable', flush=True)
    tabs.get_by_role('button', name='Close tab Check references').click()
    tabs.get_by_role('button', name='Close tab Field report.md').click()
    expect(tabs).to_have_count(0)
    expect(body).to_have_attribute('aria-label', 'Recent')
    toggle.click()
    page.keyboard.press('Escape')
    expect(rail).not_to_be_visible()
    visit('Tasks')
    expect(page.locator('.work-grid').first).to_be_visible()
    assert page.locator('.work-grid').first.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 1
    page.reload()
    expect(body).to_have_attribute('aria-label', 'Tasks')
    expect(page.locator('.work-grid').first).to_be_visible()
    assert not errors, errors
    page.unroute_all(behavior='wait')
    page.close()
    print('Modes, actions, bookmarks, drafts, and reload passed')


with ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(Path(sys.argv[1])))) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch()
    check(browser.new_page(), f'http://127.0.0.1:{server.server_port}/')
    browser.close()
    server.shutdown()
