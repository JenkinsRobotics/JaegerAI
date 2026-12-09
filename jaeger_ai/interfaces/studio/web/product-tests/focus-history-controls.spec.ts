import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Focus history can reopen a draft and toggle its row menu at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
    });
    const main = 'gateway-sess_jaeger_chat';
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.goto('/#chat');

    const history = page.getByRole('complementary', { name: 'Conversation history' });
    const threads = history.getByRole('navigation', { name: 'Focus threads' });
    const ensureHistory = async () => {
      if (!await history.isVisible()) await page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ }).click();
      await expect(history).toBeVisible();
    };
    const chat = page.locator('[data-chat-session]');
    const editor = chat.getByRole('combobox', { name: 'Message the agent' });
    await expect(chat).toHaveAttribute('data-chat-session', main);
    await ensureHistory();
    await history.getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(chat).not.toHaveAttribute('data-chat-session', main);
    const focus = (await chat.getAttribute('data-chat-session'))!;
    await editor.fill('An unsent Focus history draft');
    await ensureHistory();
    const open = threads.getByTitle('New chat', { exact: true });
    const row = open.locator('..');
    const options = row.getByRole('button', { name: 'Options for New chat', exact: true });
    const menu = page.getByRole('menu', { name: 'Options for New chat', exact: true });
    const report = [{ route: 'chat', frame: '/', state: 'Focus row with a saved draft', controls: await inventoryControls(row) }];

    await options.click();
    await expect(menu).toBeVisible();
    await options.click();
    await expect(menu).toBeHidden({ timeout: 2500 });
    await expect(options).toHaveAttribute('aria-expanded', 'false');
    await options.press('Enter');
    await expect(menu.getByRole('menuitem', { name: 'Rename' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await expect(options).toBeFocused();
    await open.click({ button: 'right' });
    await expect(menu.getByRole('menuitem', { name: 'Rename' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await expect(open).toBeFocused();

    await history.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();
    await expect(chat).toHaveAttribute('data-chat-session', main);
    await ensureHistory();
    await open.click();
    await expect(chat).toHaveAttribute('data-chat-session', focus);
    await expect(editor).toHaveValue('An unsent Focus history draft');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const route of ['ai-settings', 'ai-models']) for (const width of [390, 565, 1440]) {
  test(`Settings and Models preserve chat navigation from ${route} at ${width}px`, async ({ page }) => {
    const main = 'gateway-sess_jaeger_chat';
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
    });
    const fresh: unknown[] = [];
    await page.route('**/api/chat/fresh-topic', request => {
      fresh.push(request.request().postDataJSON());
      return request.fulfill({ json: { ok: true } });
    });
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.goto(`/#${route}`);
    const history = page.getByRole('complementary', { name: 'Conversation history' });
    const threads = history.getByRole('navigation', { name: 'Focus threads' });
    const collapse = history.getByRole('button', { name: /^Focus threads/ });
    const chat = page.locator('[data-chat-session]');
    const draft = chat.getByRole('combobox', { name: 'Message the agent' });
    const openHistory = async () => {
      if (width < 760 && !await history.isVisible()) {
        await page.getByRole('button', { name: 'Show the left panel', exact: true }).click({ timeout: 5000 });
      }
      await expect(history).toBeVisible();
    };
    const openFeature = async () => {
      await page.goto(`/#${route}`);
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
      await openHistory();
    };
    await openHistory();
    await history.getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(page).toHaveURL(/#chat$/);
    await expect(chat).not.toHaveAttribute('data-chat-session', main);
    await draft.fill('Unsent draft from the feature sidebar');
    const focus = await chat.getAttribute('data-chat-session');
    expect(focus).toBeTruthy();
    const row = threads.getByTitle('New chat', { exact: true }).first();
    await openFeature();
    if (await collapse.getAttribute('aria-expanded') === 'false') await collapse.click();
    await collapse.click();
    await expect(threads).toBeHidden();
    await collapse.click();
    await expect(row).toBeVisible();
    const options = row.locator('..').getByRole('button', { name: 'Options for New chat', exact: true });
    await options.click();
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(options).toHaveAttribute('aria-expanded', 'false');
    await row.click({ button: 'right' });
    await expect(page.getByRole('menuitem', { name: 'Rename' })).toBeFocused();
    await page.keyboard.press('Escape');

    await history.getByRole('button', { name: 'Fresh topic', exact: true }).click();
    await expect(history.getByRole('status')).toContainText('Fresh topic started');
    expect(fresh).toEqual([{ session: main }]);
    await history.getByRole('button', { name: /Continuous thread · schedules & memory/ }).click();
    await expect(chat).toHaveAttribute('data-chat-session', main);
    await openFeature();
    await row.click();
    await expect(chat).toHaveAttribute('data-chat-session', focus!);
    await expect(draft).toHaveValue('Unsent draft from the feature sidebar');
  });
}
