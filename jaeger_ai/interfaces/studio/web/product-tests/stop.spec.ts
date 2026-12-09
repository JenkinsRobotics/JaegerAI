import { expect, test } from './audit-fixture';

for (const surface of ['composer', 'agent menu'] as const) {
  test(`Stop cancels an active Gateway turn from the ${surface} and restores the Studio composer`, async ({ page }) => {
    if (surface === 'agent menu') await page.setViewportSize({ width: 565, height: 900 });
    await page.goto('/#chat');
    await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
    await page.getByRole('button', { name: 'Jaeger (Main)', exact: true }).click();
    const input = page.getByRole('combobox', { name: 'Message the agent' });
    await expect.poll(async () => (await page.request.get('/api/state').then(response => response.json())).session).toBe('gateway-sess_jaeger_chat');
    const path = '/v1/sessions/sess_jaeger_chat/queue';
    await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
    await input.fill('UI audit: hold this turn for Stop.');
    await input.press('Enter');
    await expect.poll(async () => (await page.request.get(path).then(response => response.json())).active).toBe(true);

    const agentMenu = page.getByRole('dialog', { name: 'Jaeger', exact: true });
    if (surface === 'agent menu') {
      await page.locator('.nx-menus').getByRole('button', { name: 'Jaeger', exact: true }).click();
    }
    const stop = surface === 'composer'
      ? page.getByRole('button', { name: 'Stop agent', exact: true })
      : agentMenu.getByRole('button', { name: 'Stop agent work', exact: true });
    await expect(stop).toBeVisible();
    const reply = page.waitForResponse(response => response.url().endsWith('/api/stop') && response.request().method() === 'POST', { timeout: 3000 });
    await stop.click();
    expect((await reply).ok()).toBe(true);
    if (surface === 'agent menu') {
      await expect(agentMenu.getByRole('status')).toContainText('Stop requested');
      await page.keyboard.press('Escape');
      await expect(agentMenu).toBeHidden();
    }

    await expect.poll(async () => (await page.request.get(path).then(response => response.json())).active).toBe(false);
    await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
    await expect(input).toBeEditable();
    await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Stopped by owner');
  });
}
