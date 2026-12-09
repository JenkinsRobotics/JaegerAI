import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Chat navigation opens Dispatcher and Settings without losing drafts at ${width}px`, async ({ page }, info) => {
    const main = 'gateway-sess_jaeger_chat';
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('nx-shell-jaeger-agent-dock', '0');
    });
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.goto('/#chat');
    const shell = page.locator('[data-studio-route]');
    const session = page.locator('[data-chat-session]');
    const composer = session.getByRole('combobox', { name: 'Message the agent' });
    const launch = page.getByRole('button', { name: 'New chat or view', exact: true });
    const menu = page.getByRole('dialog', { name: 'New chat or view' });
    await expect(session).toHaveAttribute('data-chat-session', main);
    await composer.fill('Preserve the Dispatcher fixture draft');
    await launch.click();
    await menu.getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(session).not.toHaveAttribute('data-chat-session', main);
    await composer.fill('Preserve this Focus fixture draft too');
    await launch.click();
    const report = [{ route: 'chat', frame: '/', state: 'New chat or view from a Focus chat', controls: await inventoryControls(menu) }];
    await menu.getByRole('button', { name: 'Jaeger (Main)', exact: true }).click();
    await expect(menu).toBeHidden();
    await expect(session).toHaveAttribute('data-chat-session', main);
    await expect(composer).toHaveValue('Preserve the Dispatcher fixture draft');

    await page.getByRole('button', { name: 'Settings section', exact: true }).click();
    const panel = page.getByLabel('Section pages').filter({ visible: true });
    const search = panel.getByRole('searchbox', { name: 'Search settings navigation' });
    await expect(search).toBeEditable();
    const settingsRoute = await shell.getAttribute('data-studio-route');
    report.push({ route: settingsRoute!, frame: '/', state: 'Settings navigation opened from Chat', controls: await inventoryControls(panel) });
    await search.fill('missing fixture setting');
    await expect(panel.getByRole('button')).toHaveCount(0);
    await search.fill('Models');
    await panel.getByRole('button', { name: 'Models', exact: true }).click();
    await expect(shell).toHaveAttribute('data-studio-route', 'models');
    await page.goto('/#chat');
    await expect(session).toHaveAttribute('data-chat-session', main);
    await expect(composer).toHaveValue('Preserve the Dispatcher fixture draft');
    await page.locator('.chat-tabs').getByRole('tab', { selected: false }).click();
    await expect(composer).toHaveValue('Preserve this Focus fixture draft too');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
