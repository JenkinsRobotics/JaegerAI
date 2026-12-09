import type { Locator } from '@playwright/test';
import { expect, inventoryControls, openShellMenu, test } from './audit-fixture';

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  test(`closing the final focus tab leaves a clean Dispatcher reopen on ${route} at ${width}px`, async ({ page }, info) => {
    const main = 'gateway-sess_jaeger_chat';
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const current = page.locator('[data-chat-session]');
    const tabs = page.locator('.chat-tabs');
    const editor = current.getByRole('combobox', { name: 'Message the agent' });
    await expect(current).toHaveAttribute('data-chat-session', main);
    await tabs.getByRole('button', { name: 'New chat tab', exact: true }).click();
    await expect(current).not.toHaveAttribute('data-chat-session', main);
    await expect(tabs.getByRole('tab')).toHaveCount(2);
    await editor.fill('Unsent draft in the focus chat');
    const dispatcherTab = tabs.getByRole('tab', { selected: false });
    const title = (await dispatcherTab.innerText()).trim();
    await tabs.getByRole('button', { name: `Close the tab ${title}`, exact: true }).click();
    await expect(tabs.getByRole('tab')).toHaveCount(1);
    await expect(tabs.getByRole('tab', { selected: true })).toHaveAccessibleName('New chat');
    const report = [{ route, frame: '/', state: 'pane: Last open focus tab', controls: await inventoryControls(tabs) }];
    await tabs.getByRole('tab', { selected: true }).click();
    await expect(editor).toHaveValue('Unsent draft in the focus chat');
    await tabs.getByRole('button', { name: 'Close the tab New chat', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
    await expect(tabs).toHaveCount(0);
    await page.getByRole('button', { name: 'Open Main Chat', exact: true }).click();
    await expect(current).toHaveAttribute('data-chat-session', main, { timeout: 4500 });
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    await expect(editor).toBeEditable({ timeout: 4500 });
    await expect(editor).toHaveValue('');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`Settings conversation switches to Dispatcher without leaving Settings at ${width}px`, async ({ page }, info) => {
    const main = 'gateway-sess_jaeger_chat';
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#config-chat');
    const shell = page.locator('[data-studio-route]');
    const current = page.locator('[data-chat-session]');
    const tabs = page.locator('.settings-surface .chat-tabs');
    const editor = current.getByRole('combobox', { name: 'Message the agent' });
    await expect(current).toHaveAttribute('data-chat-session', main);
    await editor.fill('Unsent Dispatcher draft');
    const mainTabName = (await tabs.getByRole('tab', { selected: true }).innerText()).trim();
    await tabs.getByRole('button', { name: 'New chat tab', exact: true }).click();
    await expect(current).not.toHaveAttribute('data-chat-session', main);
    const focus = (await current.getAttribute('data-chat-session'))!;
    await editor.fill('Unsent focus draft');
    const report = [{ route: 'config-chat', frame: '/', state: 'pane: Dispatcher and focus tabs in Settings', controls: await inventoryControls(tabs) }];
    await tabs.getByRole('tab', { name: mainTabName, exact: true }).click();
    await expect(shell).toHaveAttribute('data-studio-route', 'config-chat');
    await expect(current).toHaveAttribute('data-chat-session', main);
    await expect(editor).toHaveValue('Unsent Dispatcher draft');
    await tabs.getByRole('tab', { selected: false }).click();
    await expect(current).toHaveAttribute('data-chat-session', focus);
    await expect(editor).toHaveValue('Unsent focus draft');
    await expect(shell).toHaveAttribute('data-studio-route', 'config-chat');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Settings conversation opens and closes a focus chat in place at ${width}px`, async ({ page }, info) => {
    const seed = await page.request.post('/api/topic', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(seed.ok()).toBe(true);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#config-chat');
    const shell = page.locator('[data-studio-route]');
    const configChat = page.locator('.settings-surface .chat-tabs');
    const newTab = configChat.getByRole('button', { name: 'New chat tab', exact: true });
    await expect(newTab).toBeEnabled();
    const previous = configChat.getByRole('tab', { selected: true });
    const previousTitle = (await previous.innerText()).trim();
    const active = page.locator('[data-chat-session]');
    const previousSession = await active.getAttribute('data-chat-session');
    await newTab.click();
    await expect(active).not.toHaveAttribute('data-chat-session', previousSession!);
    const opened = configChat.getByRole('tab', { selected: true });
    const openedName = previousTitle === 'New chat' ? 'New chat (2 of 2)' : 'New chat';
    await expect(opened).toHaveAccessibleName(openedName);
    const focusSession = await active.getAttribute('data-chat-session');
    const report = [{ route: 'config-chat', frame: '/', state: 'Settings conversation focus tab', controls: await inventoryControls(configChat) }];
    const draft = active.getByRole('combobox', { name: 'Message the agent' });
    await draft.fill('Temporary focus draft');
    const originalName = previousTitle === 'New chat' ? 'New chat (1 of 2)' : previousTitle;
    await configChat.getByRole('tab', { name: originalName, exact: true }).click();
    await expect(active).toHaveAttribute('data-chat-session', previousSession!);
    await configChat.getByRole('tab', { name: openedName, exact: true }).click();
    await expect(active).toHaveAttribute('data-chat-session', focusSession!);
    await expect(draft).toHaveValue('Temporary focus draft');
    await configChat.getByRole('button', { name: `Close the tab ${openedName}`, exact: true }).click();
    await expect(active).toHaveAttribute('data-chat-session', previousSession!);
    await expect(configChat.getByRole('tab', { name: previousTitle, exact: true })).toHaveAttribute('aria-selected', 'true');
    await newTab.click();
    await expect(active).not.toHaveAttribute('data-chat-session', previousSession!);
    const latestSession = await active.getAttribute('data-chat-session');
    await configChat.getByRole('button', { name: `Close the tab ${originalName}`, exact: true }).click();
    await expect(configChat.getByRole('tab')).toHaveCount(1);
    await expect(active).toHaveAttribute('data-chat-session', latestSession!);
    await expect(draft).toBeEditable();
    await expect(shell).toHaveAttribute('data-studio-route', 'config-chat');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`Context opens a clean focus chat without sending at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    let sent = 0;
    await page.route('**/api/chat', route => {
      sent++;
      return route.abort();
    });
    await page.goto('/#chat');
    const active = page.locator('[data-chat-session]');
    const editor = active.getByRole('combobox', { name: 'Message the agent' });
    await expect(editor).toBeEditable();
    const original = await active.getAttribute('data-chat-session');
    await editor.fill('Leave this fixture draft in the original chat');
    await openShellMenu(page, 'Context');
    const context = page.getByRole('dialog', { name: 'Context', exact: true });
    const report = [{ route: 'chat', frame: '/', state: 'dialog: Context', controls: await inventoryControls(context) }];
    await context.getByRole('button', { name: 'New chat (empty context)', exact: true }).click();
    await expect(context).toBeHidden();
    await expect(active).not.toHaveAttribute('data-chat-session', original!);
    await expect(editor).toBeEditable();
    await expect(editor).toHaveValue('');
    const history = page.getByRole('complementary', { name: 'Conversation history' });
    if (!await history.isVisible()) await page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ }).click();
    const current = history.getByRole('navigation', { name: 'Focus threads' }).locator('button[aria-current=page]');
    await expect(current).toBeVisible();
    expect(sent).toBe(0);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  const title = route === 'chat' ? 'chat composer menus and utilities work' : 'Settings conversation composer menus and utilities work';
  test(`${title} at ${width}px`, async ({ page }, info) => {
    const report: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }[] = [];
    const capture = async (state: string, region: Locator) => {
      report.push({ route, frame: '/', state, controls: await inventoryControls(region) });
    };
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      Object.defineProperty(navigator, 'clipboard', { value: { readText: async () => 'Fixture clipboard draft' } });
    });
    let settings = await (await page.request.get('/api/settings')).json();
    settings.voice = { ...settings.voice, enabled: false, speak_replies: false, microphone_enabled: false };
    let state = await (await page.request.get('/api/state')).json();
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/state', route => route.fulfill({ json: state }));
    await page.route('**/api/models', route => route.fulfill({ json: [{ id: 'fixture-local', path: '/fixture/model.gguf', source: 'local' }] }));
    await page.route('**/api/models/discover', route => route.fulfill({ json: [{ id: 'fixture-provider', source: 'provider' }] }));
    const writes: { agent?: Record<string, unknown>; voice?: Record<string, unknown> }[] = [];
    await page.route('**/api/chat/settings', route => {
      const patch = route.request().postDataJSON() as typeof writes[number];
      writes.push(patch);
      settings = { ...settings, agent: { ...settings.agent, ...patch.agent }, voice: { ...settings.voice, ...patch.voice } };
      if (patch.voice?.speak_replies === true) settings.voice.enabled = true;
      if (patch.agent?.model) state = { ...state, model: patch.agent.model };
      return route.fulfill({ json: { settings, state, restarted: false } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const composer = page.getByRole('combobox', { name: 'Message the agent' });
    await expect(composer).toBeEditable();
    const suggestion = page.getByRole('button', { name: 'Next-prompt suggestions' });
    const previous = await suggestion.getAttribute('aria-pressed');
    await suggestion.click();
    await expect(suggestion).toHaveAttribute('aria-pressed', previous === 'true' ? 'false' : 'true');
    await suggestion.click();
    await expect(suggestion).toHaveAttribute('aria-pressed', previous!);

    await page.getByRole('button', { name: 'Preview clipboard' }).click();
    const clipboard = page.getByRole('region', { name: 'Clipboard preview' });
    await expect(clipboard).toContainText('Fixture clipboard draft');
    await capture('pane: Clipboard preview', clipboard);
    await page.getByRole('button', { name: 'Insert clipboard text' }).click();
    await expect(composer).toHaveValue('Fixture clipboard draft');
    await composer.clear();
    const [picker] = await Promise.all([
      page.waitForEvent('filechooser'),
      page.getByRole('button', { name: 'Attach images' }).click(),
    ]);
    expect(await picker.element().getAttribute('accept')).toBe('image/png,image/jpeg');

    const add = page.getByRole('button', { name: 'Add to the message' });
    await add.click();
    const addMenu = page.getByRole('dialog', { name: 'Add', exact: true });
    await expect(addMenu).toBeVisible();
    await capture('dialog: Add to the message', addMenu);
    await page.keyboard.press('Escape');
    await expect(addMenu).toBeHidden();
    await expect(add).toBeFocused();

    const permissions = page.getByRole('button', { name: /^Agent access:/ });
    await permissions.click();
    const access = page.getByRole('dialog', { name: 'Chat permissions' });
    await access.getByRole('button', { name: /^Chat only/ }).click();
    await capture('dialog: Chat permissions', access);
    await expect(permissions).toHaveAccessibleName('Agent access: Chat only');
    expect(writes.at(-1)).toEqual({ agent: { tools_enabled: false, read_only_tools: false } });
    await access.getByRole('button', { name: /^Read only/ }).click();
    await expect(permissions).toHaveAccessibleName('Agent access: Read only');
    expect(writes.at(-1)?.agent).toMatchObject({ tools_enabled: true, read_only_tools: true });
    await access.getByRole('button', { name: /^Full access/ }).click();
    await expect(permissions).toHaveAccessibleName('Agent access: Gateway permissions');
    await access.getByText('Task limits & helpers', { exact: true }).click();
    const full = access.getByRole('button', { name: /^Full access/ });
    await expect(full).toHaveAttribute('aria-pressed', 'true');
    await full.click();
    await expect(full).toBeEnabled();
    await expect(permissions).toHaveAccessibleName('Agent access: Gateway permissions');
    const delegation = access.getByRole('checkbox', { name: 'Allow delegation' });
    const allowDelegation = !await delegation.isChecked();
    if (allowDelegation) await delegation.check();
    else await delegation.uncheck();
    await access.getByRole('spinbutton', { name: 'Tool calls per turn' }).fill('7');
    await capture('dialog: Task limits & helpers', access);
    await access.getByRole('button', { name: 'Apply agent controls' }).click();
    await expect(access.getByRole('status')).toContainText('Saved.');
    expect(writes.at(-1)?.agent).toMatchObject({ helpers_enabled: allowDelegation, max_tool_calls: 7 });
    await expect(delegation).toBeChecked({ checked: allowDelegation });
    await access.getByRole('button', { name: 'Close chat controls' }).click();
    await expect(access).toBeHidden();

    const model = page.getByRole('button', { name: /Choose chat model/ });
    await model.click();
    const models = page.getByRole('dialog', { name: 'Chat model' });
    const search = models.getByRole('textbox', { name: 'Search models' });
    await search.fill('no fixture match');
    await expect(models.getByRole('button', { name: /fixture-local/ })).toHaveCount(0);
    await expect(search).toHaveValue('no fixture match');
    await capture('dialog: Model search without matches', models);
    await models.getByRole('button', { name: 'Clear model search', exact: true }).click();
    await expect(search).toHaveValue('');
    await expect(search).toBeFocused();
    await expect(models.getByRole('button', { name: /fixture-local/ })).toBeVisible();
    await models.getByRole('button', { name: 'Refresh provider models' }).click();
    await expect(models.getByRole('button', { name: /fixture-provider/ })).toBeVisible();
    await capture('dialog: Provider models', models);
    await models.getByRole('button', { name: /fixture-provider/ }).click();
    await expect(model).toHaveAccessibleName(/fixture-provider.*Choose chat model/);
    expect(writes.at(-1)).toEqual({ agent: { model: 'fixture-provider', model_path: '' } });
    await page.keyboard.press('Escape');
    await expect(models).toBeHidden();

    const voice = page.getByRole('button', { name: 'Chat voice controls' });
    await voice.click();
    const voiceMenu = page.getByRole('dialog', { name: 'Chat voice' });
    const speak = voiceMenu.getByRole('checkbox', { name: 'Speak replies' });
    await expect(speak).not.toBeChecked();
    await speak.click();
    await expect(speak).toBeChecked();
    expect(writes.at(-1)).toEqual({ voice: { speak_replies: true } });
    await expect(page.getByRole('button', { name: 'Dictate', exact: true })).toBeEnabled();
    await speak.click();
    await expect(speak).not.toBeChecked();
    expect(writes.at(-1)).toEqual({ voice: { speak_replies: false } });
    await voiceMenu.getByText('Voice & microphone settings', { exact: true }).click();
    await voiceMenu.getByRole('combobox', { name: 'Voice' }).fill('af_heart');
    const mic = voiceMenu.getByRole('checkbox', { name: 'Live microphone' });
    await capture('dialog: Voice & microphone settings', voiceMenu);
    await mic.check();
    await voiceMenu.getByRole('button', { name: 'Apply voice settings' }).click();
    await expect(voiceMenu.getByRole('status')).toContainText('Saved.');
    expect(writes.at(-1)).toEqual({ voice: { enabled: true, voice: 'af_heart', microphone_enabled: true } });
    await page.keyboard.press('Escape');
    await expect(voiceMenu).toBeHidden();
    await model.click();
    await models.getByRole('button', { name: 'Providers, routing & model settings' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'models');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`Chat opens permissions and model menus with no selected model at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = await (await page.request.get('/api/settings')).json();
    Object.assign(settings.agent, { tools_enabled: true, read_only_tools: false, disabled_tools: [] });
    const conversation = await (await page.request.get('/api/conversation')).json();
    const state = { ...conversation.state, product: '', provider: '', model: '', status: 'ready', ready: true };
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/state', route => route.fulfill({ json: state }));
    await page.route('**/api/conversation*', route => route.fulfill({ json: { ...conversation, state } }));
    await page.route('**/api/models', route => route.fulfill({ json: [] }));
    const writes: unknown[] = [];
    await page.route('**/api/chat/settings', route => {
      writes.push(route.request().postDataJSON());
      return route.abort();
    });
    await page.goto('/#chat');
    await expect(page.locator('[data-chat-session]')).toHaveAttribute('data-chat-session', state.session);
    const editor = page.getByRole('combobox', { name: 'Message the agent' });
    await editor.fill('Leave the fixture draft intact');
    const permissions = page.getByRole('button', { name: 'Agent access: Full access', exact: true });
    await permissions.click();
    const access = page.getByRole('dialog', { name: 'Chat permissions' });
    await expect(access.getByRole('button', { name: /^Full access/ })).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Escape');
    await expect(access).toBeHidden();

    const models = page.getByRole('button', { name: 'Choose model — Choose chat model', exact: true });
    await models.click();
    const picker = page.getByRole('dialog', { name: 'Chat model' });
    await expect(picker.getByRole('textbox', { name: 'Search models' })).toBeEditable();
    await page.keyboard.press('Escape');
    await expect(picker).toBeHidden();
    await expect(editor).toHaveValue('Leave the fixture draft intact');
    expect(writes).toEqual([]);
  });
}
