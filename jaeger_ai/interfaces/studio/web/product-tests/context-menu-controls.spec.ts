import { expect, inventoryControls, openShellMenu, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Context menu opens tasks and the new focus chat from Workspace at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await page.goto('/#workspace');
    const shell = page.locator('[data-studio-route]');
    await expect(shell).toHaveAttribute('data-studio-route', 'workspace');
    const menu = page.getByRole('dialog', { name: 'Context', exact: true });
    const oldSession = (await (await page.request.get('/api/state')).json()).session;
    const trigger = await openShellMenu(page, 'Context');
    await expect(menu.getByText('Gateway context', { exact: true })).toBeVisible();
    await expect(menu.getByText('Compaction follows Gateway model settings.')).toBeVisible();
    const report = [{ route: 'workspace', frame: '/', state: 'dialog: Gateway context', controls: await inventoryControls(menu) }];
    await menu.getByRole('button', { name: 'Tasks & helpers', exact: true }).click();
    await expect(menu).toBeHidden();
    await expect(shell).toHaveAttribute('data-studio-route', 'tasks');

    await openShellMenu(page, 'Context');
    report.push({ route: 'tasks', frame: '/', state: 'dialog: Gateway context', controls: await inventoryControls(menu) });
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await expect(trigger).toBeFocused();

    await openShellMenu(page, 'Context');
    await menu.getByRole('button', { name: 'Tasks & helpers', exact: true }).click();
    await expect(menu).toBeHidden();
    await expect(shell).toHaveAttribute('data-studio-route', 'tasks');
    await openShellMenu(page, 'Context');
    const created = page.waitForResponse(response => new URL(response.url()).pathname === '/api/topic' && response.request().method() === 'POST');
    await menu.getByRole('button', { name: 'New chat (empty context)', exact: true }).click();
    const response = await created;
    expect(response.ok()).toBe(true);
    const { session } = await response.json();
    expect(session).toBeTruthy();
    expect(session).not.toBe(oldSession);
    expect(session).not.toBe('gateway-sess_jaeger_chat');
    await expect(menu).toBeHidden();
    await expect(shell).toHaveAttribute('data-studio-route', 'chat', { timeout: 4500 });
    const chat = page.locator('[data-chat-session]');
    await expect(chat).toHaveAttribute('data-chat-session', session);
    await expect(chat.getByRole('combobox', { name: 'Message the agent' })).toBeEditable();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
