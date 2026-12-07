import { expect, test } from '@playwright/test';

test('Stop cancels an active Gateway turn and restores the Studio composer', async ({ page }) => {
  await page.goto('/#chat');
  await page.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();
  const input = page.getByRole('combobox', { name: 'Message the agent' });
  await expect.poll(async () => (await page.request.get('/api/state').then(response => response.json())).session).toBe('gateway-sess_jaeger_chat');
  const path = '/v1/sessions/sess_jaeger_chat/queue';
  await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
  await input.fill('UI audit: hold this turn for Stop.');
  await input.press('Enter');
  await expect.poll(async () => (await page.request.get(path).then(response => response.json())).active).toBe(true);

  const stop = page.getByRole('button', { name: 'Stop agent', exact: true });
  await expect(stop).toBeVisible();
  const reply = page.waitForResponse(response => response.url().endsWith('/api/stop') && response.request().method() === 'POST', { timeout: 3000 });
  await stop.click();
  expect((await reply).ok()).toBe(true);

  await expect.poll(async () => (await page.request.get(path).then(response => response.json())).active).toBe(false);
  await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
  await expect(input).toBeEditable();
  await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Stopped by owner');
});
