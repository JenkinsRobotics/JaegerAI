import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';
import { randomUUID } from 'node:crypto';
import type { Conversation, State } from '../src/types';

for (const width of [390, 565, 1440]) {
  test(`each specialist and focus chat reopens beside the Dispatcher at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
    });
    await page.goto('/#chat');
    const sidebar = page.getByRole('complementary', { name: 'Conversation history' });
    const opener = page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ });
    const openHistory = async () => {
      await expect(sidebar.or(opener).first()).toBeVisible();
      if (!await sidebar.isVisible()) await opener.click();
      await expect(sidebar).toBeVisible();
    };
    const report: Array<{ route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }> = [];
    const capture = async (state: string, scope = sidebar) => report.push({
      route: 'chat', frame: '/', state, controls: await inventoryControls(scope),
    });
    const conversation = page.locator('[data-chat-session]');
    const editor = conversation.getByRole('combobox', { name: 'Message the agent' });
    const newMenu = page.getByRole('button', { name: 'New chat or view', exact: true });
    const specialists = [
      ['Coder', 'coder'], ['Ops', 'ops'], ['Researcher', 'researcher'], ['Creator', 'creator'],
    ] as const;
    const openBot = async (name: string, id: string) => {
      await openHistory();
      const row = sidebar.getByRole('button', { name: `${name} Idle`, exact: true });
      const start = performance.now();
      await row.click();
      await expect(conversation).toHaveAttribute('data-chat-session', `gateway-sess_bot_${id}`, { timeout: 4500 });
      await expect(editor).toBeEditable({ timeout: 4500 });
      timings.push({ chat: name, milliseconds: Math.round(performance.now() - start) });
    };
    const timings: Array<{ chat: string; milliseconds: number }> = [];
    await openHistory();
    await expect(sidebar.getByRole('button', { name: 'Creator Idle', exact: true })).toBeVisible();
    await capture('page: Direct specialist navigation');
    for (const [name, id] of specialists) {
      await openBot(name, id);
      await expect(conversation.getByRole('status', { name: `${name} work status` })).toContainText('Idle');
      await editor.fill(`Unsent fixture draft for ${name}`);
    }

    await newMenu.click();
    await page.getByRole('dialog', { name: 'New chat or view' })
      .getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(conversation).toHaveAttribute('data-chat-session', /^(?!gateway-sess_(?:bot_|jaeger_chat)).+$/);
    const focus = (await conversation.getAttribute('data-chat-session'))!;
    expect(focus).not.toBe('gateway-sess_jaeger_chat');
    await editor.fill('Unsent fixture draft for Focus');
    await openHistory();
    const focusRow = sidebar.getByRole('navigation', { name: 'Focus threads' }).locator('.history-open[aria-current=page]');
    await expect(focusRow).toBeVisible();
    const focusTitle = (await focusRow.getAttribute('title'))!;
    const savedFocus = sidebar.getByRole('navigation', { name: 'Focus threads' }).getByTitle(focusTitle, { exact: true });
    await capture('page: Direct specialists and selected focus chat');
    if (width < 760) {
      await page.keyboard.press('Escape');
      await expect(sidebar).toBeHidden();
    }
    await newMenu.click();
    await capture('dialog: New chat or view with open chat tabs', page.getByRole('dialog', { name: 'New chat or view' }));
    await page.getByRole('button', { name: 'Close all chat tabs', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
    await expect(page.getByRole('tab')).toHaveCount(0);
    await expect(editor).toHaveCount(0);
    const main = page.getByRole('button', { name: 'Open Main Chat', exact: true });
    await openHistory();
    await expect(savedFocus).toBeVisible({ timeout: 4500 });
    if (width < 760) await page.keyboard.press('Escape');
    const start = performance.now();
    await main.click();
    await expect(conversation).toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat', { timeout: 4500 });
    await expect(editor).toBeEditable({ timeout: 4500 });
    timings.push({ chat: 'Dispatcher after closing all tabs', milliseconds: Math.round(performance.now() - start) });
    await expect(editor).toHaveValue('');
    for (const [name, id] of specialists) {
      await openBot(name, id);
      await expect(editor).toHaveValue(`Unsent fixture draft for ${name}`);
    }
    await openHistory();
    await savedFocus.click({ timeout: 4500 });
    await expect(conversation).toHaveAttribute('data-chat-session', focus);
    await expect(editor).toHaveValue('Unsent fixture draft for Focus');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    await info.attach('isolated-chat-open-timings', { body: JSON.stringify({ width, timings }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`the history sidebar opens Main and Focus chats and preserves drafts at ${width}px`, async ({ page }, info) => {
    const mainSession = 'gateway-sess_jaeger_chat';
    let createdSession = '';
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.route('**/api/conversation', async route => {
      const response = await route.fetch();
      const value: Conversation = await response.json();
      if (value.state.session !== mainSession && value.state.session) createdSession ||= value.state.session;
      await route.fulfill({
        response,
        json: { ...value, conversations: value.conversations.filter(chat => chat.id === mainSession || chat.id === createdSession) },
      });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
    });
    await page.goto('/#chat');
    const sidebar = page.getByRole('complementary', { name: 'Conversation history' });
    const opener = page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ });
    const openHistory = async () => {
      await expect(sidebar.or(opener).first()).toBeVisible();
      if (!await sidebar.isVisible()) await opener.click();
      await expect(sidebar).toBeVisible();
    };
    const report: Array<{ route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }> = [];
    const capture = async (state: string) => report.push({ route: 'chat', frame: '/', state, controls: await inventoryControls(sidebar) });
    const threads = sidebar.getByRole('navigation', { name: 'Focus threads' });
    const collapse = sidebar.getByRole('button', { name: /^Focus threads/ });
    const conversation = page.locator('[data-chat-session]');
    const editor = conversation.getByRole('combobox', { name: 'Message the agent' });
    await openHistory();
    await expect(collapse).toHaveAccessibleName(/^Focus threads \(0\)/);
    await capture('pane: focus list empty');
    await collapse.click();
    await expect(threads).toBeHidden();
    await capture('pane: focus list collapsed and empty');
    await collapse.click();
    await expect(threads).toBeVisible();
    await sidebar.getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(conversation).toHaveAttribute('data-chat-session', /^(?!gateway-sess_jaeger_chat$).+/);
    const session = (await conversation.getAttribute('data-chat-session'))!;
    await expect(editor).toBeEditable();
    await editor.fill('Fixture focus draft that should survive navigation');

    await openHistory();
    await expect(collapse).toHaveAccessibleName(/^Focus threads \(1\)/);
    const focusRow = threads.getByRole('button', { name: /^New chat(?! tab)/ }).first();
    await expect(focusRow).toHaveAttribute('aria-current', 'page');
    await capture('pane: focus list with saved chat');
    await collapse.click();
    await expect(focusRow).toBeHidden();
    await capture('pane: focus list collapsed with saved chat');
    await collapse.click();
    await expect(focusRow).toHaveAttribute('aria-current', 'page');
    await sidebar.getByRole('button', { name: /Continuous thread · schedules & memory/ }).click();
    await expect(conversation).toHaveAttribute('data-chat-session', mainSession);
    await expect(editor).toBeEditable();
    await expect(editor).toHaveValue('');
    await openHistory();
    const options = threads.getByRole('button', { name: 'Options for New chat', exact: true });
    await options.click();
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeHidden();
    await openHistory();
    await focusRow.click();
    await expect(conversation).toHaveAttribute('data-chat-session', session);
    await expect(editor).toHaveValue('Fixture focus draft that should survive navigation');

    const captureGatewaySidebar = async (state: string) => report.push({
      route: 'ai-chat', frame: '/', state, controls: await inventoryControls(sidebar),
    });
    const openGatewayChat = async () => {
      await page.goto('/#ai-chat');
      await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
      await expect(nativeFeature(page).getByRole('textbox', { name: 'Message Jaeger' })).toBeVisible();
      await openHistory();
    };
    const freshTopics: unknown[] = [];
    await page.route('**/api/chat/fresh-topic', request => {
      freshTopics.push(request.request().postDataJSON());
      return request.fulfill({ json: { ok: true } });
    });
    await openGatewayChat();
    await captureGatewaySidebar('pane: Gateway conversation with a saved focus chat');
    await collapse.click();
    await expect(threads).toBeHidden();
    await collapse.click();
    await options.click();
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeHidden();
    await focusRow.click({ button: 'right' });
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeHidden();
    await openHistory();
    await sidebar.getByRole('button', { name: 'Fresh topic', exact: true }).click();
    await expect(sidebar.getByRole('status')).toContainText('Fresh topic started');
    expect(freshTopics).toEqual([{ session: mainSession }]);
    await sidebar.getByRole('button', { name: /Continuous thread · schedules & memory/ }).click();
    await expect(conversation).toHaveAttribute('data-chat-session', mainSession);
    await openGatewayChat();
    await focusRow.click();
    await expect(conversation).toHaveAttribute('data-chat-session', session);

    for (const [name, id] of [['Coder', 'coder'], ['Ops', 'ops'], ['Researcher', 'researcher'], ['Creator', 'creator']]) {
      await openGatewayChat();
      const search = sidebar.getByRole('searchbox', { name: 'Search conversations' });
      const agents = sidebar.getByRole('list', { name: 'Agent direct messages' });
      await search.fill(name);
      await expect(agents.getByRole('button')).toHaveCount(1);
      await agents.getByRole('button', { name: `${name} Idle`, exact: true }).click();
      await expect(conversation).toHaveAttribute('data-chat-session', `gateway-sess_bot_${id}`);
      await expect(editor).toBeEditable();
      await expect(conversation.getByRole('status', { name: `${name} work status` })).toContainText('Idle');
    }

    await openGatewayChat();
    await sidebar.getByRole('searchbox', { name: 'Search conversations' }).clear();
    await sidebar.getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(page).toHaveURL(/#chat$/);
    await expect(conversation).not.toHaveAttribute('data-chat-session', session);
    await expect(conversation).not.toHaveAttribute('data-chat-session', mainSession);
    await expect(editor).toBeEditable();
    await expect(editor).toHaveValue('');
    await page.unrouteAll({ behavior: 'wait' });
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`Fresh topic targets Main Chat while a specialist chat is open at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '1'));
    const requests: unknown[] = [];
    await page.route('**/api/chat/fresh-topic', request => {
      const body = request.request().postDataJSON();
      requests.push(body);
      return request.fulfill(body.session === 'gateway-sess_jaeger_chat'
        ? { json: { ok: true } }
        : { status: 409, json: { error: 'Fixture rejected a reset outside Main Chat.' } });
    });
    await page.goto('/#chat');
    const sidebar = page.getByRole('complementary', { name: 'Conversation history' });
    const openHistory = async () => {
      if (width < 760 && !await sidebar.isVisible()) {
        await page.getByRole('button', { name: 'Show the left panel', exact: true }).click();
      }
      await expect(sidebar).toBeVisible();
    };
    await openHistory();
    await sidebar.getByRole('button', { name: /^Coder\b/ }).click();
    const draft = page.locator('[data-chat-session="gateway-sess_bot_coder"]')
      .getByRole('combobox', { name: 'Message the agent' });
    await expect(draft).toBeEditable();
    await draft.fill('Unsent fixture draft for Coder');
    await openHistory();
    const report = [{ route: 'chat', frame: '/', state: 'Specialist chat with open sidebar', controls: await inventoryControls(sidebar) }];
    await sidebar.getByRole('button', { name: 'Fresh topic', exact: true }).click();
    await expect(sidebar.getByRole('status').filter({ hasText: 'Fresh topic started' })).toBeVisible({ timeout: 4500 });
    expect(requests).toEqual([{ session: 'gateway-sess_jaeger_chat' }]);
    await expect(draft).toHaveValue('Unsent fixture draft for Coder');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('docked Main Chat and specialist rows stay clickable as the pointer enters at 937px', async ({ page }) => {
  await page.setViewportSize({ width: 937, height: 912 });
  await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '1'));
  await page.goto('/#chat');
  const sidebar = page.locator('.nx-dock #conversation-history');
  const coder = sidebar.getByRole('button', { name: 'Coder Idle', exact: true });
  await expect(coder).toBeEnabled();
  await coder.click();
  await expect(page.locator('[data-chat-session="gateway-sess_bot_coder"]')).toBeVisible();
  const mainRow = sidebar.locator('.ucs-main-open');
  await expect(mainRow).toBeEnabled();
  const composer = page.locator('[data-chat-session="gateway-sess_jaeger_chat"]')
    .getByRole('combobox', { name: 'Message the agent' });
  const bounds = await mainRow.boundingBox();
  if (!bounds) throw new Error('Main Chat row is outside the dock');
  await page.mouse.click(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  await expect(composer).toBeVisible({ timeout: 3500 });
  await expect(mainRow).toHaveAttribute('aria-current', 'page');
  await expect(mainRow.getByText('Continuous thread · schedules & memory')).toBeVisible();
  await coder.hover();
  await expect(coder.getByText('Idle', { exact: true })).toBeVisible();
});

test('dispatcher history and drafting appear before the session switch finishes', async ({ page }) => {
  const main = 'gateway-sess_jaeger_chat';
  const coder = 'gateway-sess_bot_coder';
  const draftText = 'Draft for the dispatcher';
  let selected = coder;
  let switches = 0;
  let finishSwitch!: () => void;
  const switchGate = new Promise<void>(resolve => { finishSwitch = resolve; });
  await page.route('**/api/chat/main', async route => {
    switches++;
    await switchGate;
    selected = main;
    await route.fulfill({ json: { ok: true } });
  });
  await page.route('**/api/state', async route => {
    const response = await route.fetch();
    const state: State = await response.json();
    await route.fulfill({ response, json: { ...state, session: selected, status: 'ready', queued: 0 } });
  });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const value: Conversation = await response.json();
    await route.fulfill({ response, json: {
      ...value,
      state: { ...value.state, session: selected, status: 'ready', queued: 0 },
      history: selected === main ? [{ id: 8, user: 'Saved prompt', answer: 'Saved reply', outcome: 'completed' }] : [],
      conversations: [
        { id: main, title: 'Jaeger Chat', created: 1, updated: 1, turns: 1 },
        { id: coder, title: 'Coder · Direct', created: 1, updated: 1, turns: 0 },
      ],
    } });
  });
  await page.route('**/v1/sessions/sess_jaeger_chat/messages?page=latest', route => route.fulfill({ json: {
    messages: [{ id: 8, role: 'assistant', content: 'Saved reply' }],
  } }));
  await page.setViewportSize({ width: 565, height: 724 });
  await page.goto('/#chat');
  await expect(page.getByRole('tab', { name: 'Coder · Direct' })).toBeVisible();
  await page.getByRole('button', { name: 'Show the left panel' }).click();
  await page.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();

  try {
    await expect(page.getByRole('log', { name: 'Recent dispatcher messages' })).toContainText('Saved reply');
    const previewDraft = page.getByRole('textbox', { name: 'Draft a message to the dispatcher' });
    await expect(previewDraft).toBeInViewport();
    await previewDraft.fill(draftText);
    await expect(page.getByRole('button', { name: 'Send message' })).toHaveCount(0);
  } finally {
    finishSwitch();
  }
  const log = page.getByRole('log', { name: 'Conversation', exact: true });
  await log.getByRole('button', { name: /Show earlier history/ }).click();
  await expect(log).toContainText('Saved reply');
  await expect(page.getByRole('combobox', { name: 'Message the agent' })).toHaveValue(draftText);
  await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
  await page.getByRole('button', { name: 'Close all chat tabs', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('tab')).toHaveCount(0);
  await page.getByRole('button', { name: 'Open Main Chat', exact: true }).click();
  await log.getByRole('button', { name: /Show earlier history/ }).click();
  await expect(log).toContainText('Saved reply');
  expect(switches).toBe(1);
  await page.getByRole('button', { name: 'Close the tab Jaeger Chat' }).click();
  await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
});

test('a direct chat reflects Gateway work and reads the reply without reopening', async ({ page }) => {
  const coder = 'gateway-sess_bot_coder';
  let presence: 'idle' | 'working' = 'idle';
  let settled = false;
  await page.route('**/v1/bots', route => route.fulfill({ json: { bots: [{
    bot_id: 'coder', name: 'Coder', role: 'Engineering', color: '#38bdf8', presence,
    status_line: 'Reviewing the release checklist', waiting_count: 0, message_count: settled ? 2 : 0,
    last_activity_at: settled ? 2 : 1,
  }] } }));
  await page.route('**/api/state', async route => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), session: coder, status: 'ready', queued: 0 } });
  });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const value: Conversation = await response.json();
    await route.fulfill({ response, json: {
      ...value,
      state: { ...value.state, session: coder, status: 'ready', queued: 0 },
      history: settled ? [{ id: 3, user: 'Dispatcher: Review checklist', answer: 'Review complete.', outcome: 'completed' }] : [],
      conversations: [{ id: coder, title: 'Coder · Direct', created: 1, updated: 1, turns: settled ? 1 : 0 }],
    } });
  });
  await page.goto('/#chat');
  const status = page.getByRole('status', { name: 'Coder work status' });
  await expect(status).toContainText('Idle');
  presence = 'working';
  await expect(status).toContainText('Working · Reviewing the release checklist');
  presence = 'idle';
  settled = true;
  await expect(status).toContainText('Idle');
  await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Review complete.');
  await page.unrouteAll({ behavior: 'wait' });
});

test('a late status response from an agent chat cannot replace the selected dispatcher chat', async ({ page }) => {
  const main = 'gateway-sess_jaeger_chat';
  const coder = 'gateway-sess_bot_coder';
  let selected = coder;
  let holdNextStatus = false;
  let releaseStatus!: () => void;
  let statusStarted!: () => void;
  const released = new Promise<void>(resolve => { releaseStatus = resolve; });
  const started = new Promise<void>(resolve => { statusStarted = resolve; });
  await page.addInitScript(() => {
    window.EventSource = class extends window.EventSource {
      constructor(url: string | URL, options?: EventSourceInit) {
        super(url, options);
        if (String(url) === '/events') {
          window.addEventListener('audit-status-event', () => this.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({ event: 'state' }),
          })));
        }
      }
    };
  });
  await page.route('**/api/chat/main', async route => {
    selected = main;
    await route.fulfill({ json: { ok: true } });
  });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const conversation: Conversation = await response.json();
    await route.fulfill({ json: {
      ...conversation, history: [], state: { ...conversation.state, session: selected, status: 'ready', queued: 0 },
    } });
  });
  await page.route('**/api/state', async route => {
    const session = selected;
    if (holdNextStatus) {
      holdNextStatus = false;
      statusStarted();
      await released;
    }
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), session, status: 'ready', queued: 0 } });
  });
  await page.goto('/#chat');
  await expect(page.locator(`[data-chat-session="${coder}"]`)).toBeVisible();
  holdNextStatus = true;
  await page.evaluate(() => window.dispatchEvent(new Event('audit-status-event')));
  try {
    await started;
    await page.getByRole('button', { name: 'New chat or view' }).click();
    await page.getByRole('button', { name: 'Jaeger (Main)', exact: true }).click();
    await expect(page.locator(`[data-chat-session="${main}"]`)).toBeVisible();
    const response = page.waitForResponse(next => new URL(next.url()).pathname === '/api/conversation', { timeout: 5000 });
    releaseStatus();
    expect((await (await response).json()).state.session).toBe(main);
    await expect(page.locator(`[data-chat-session="${main}"]`)).toBeVisible();
  } finally {
    releaseStatus();
  }
});

test('Main Chat dispatches real Gateway work and the specialist chat shows its receipt', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '1'));
  await page.goto('/#chat');
  const sidebar = page.getByLabel('Conversation history');
  const coder = sidebar.getByRole('button', { name: /^Coder\b/ });
  await expect(coder).toContainText('Idle');
  await sidebar.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();
  const main = page.locator('[data-chat-session="gateway-sess_jaeger_chat"]');
  await expect(main.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
  const editor = main.getByRole('combobox', { name: 'Message the agent' });
  const run = randomUUID();
  const prompt = `UI audit: ask Coder to verify the dispatcher brief. Run ${run}.`;
  await editor.fill(prompt);
  await expect(editor).toHaveValue(prompt);
  const submitted = page.waitForRequest(request => new URL(request.url()).pathname === '/api/chat' && request.method() === 'POST', { timeout: 5000 });
  await editor.press('Enter');
  expect((await submitted).postDataJSON()).toMatchObject({ text: prompt, session: 'gateway-sess_jaeger_chat' });
  const dispatch = main.locator('.exchange').filter({ hasText: prompt });
  await expect(dispatch.getByText('Assigned the dispatcher brief to Coder.', { exact: true })).toBeVisible({ timeout: 15000 });
  await expect(coder).toContainText('Working', { timeout: 10000 });
  await coder.click();
  const status = page.getByRole('status', { name: 'Coder work status' });
  await expect(status).toContainText('Working');
  const chat = page.getByRole('log', { name: 'Conversation', exact: true });
  const receipt = chat.locator('.exchange').filter({ hasText: `Run ${run}.` }).getByText(/DISPATCH-[0-9a-f]{32}/);
  await expect(receipt).toBeVisible({ timeout: 30000 });
  await expect(status).toContainText('Idle');
  const proof = (await receipt.innerText()).match(/DISPATCH-[0-9a-f]{32}/)![0];
  const stored = await page.request.get('/v1/bots/coder/messages');
  expect(stored.ok()).toBe(true);
  expect(await stored.text()).toContain(proof);
  await sidebar.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();
  await expect(page.locator('[data-chat-session="gateway-sess_jaeger_chat"]')).toBeVisible();
});
