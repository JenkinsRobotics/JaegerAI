import { expect, test } from './audit-fixture';

test('a busy Dispatcher keeps queued edits, removals and steering in the right session', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#chat');
  const main = page.getByRole('button', { name: /\(Main\).*Continuous thread/ });
  if (!await main.isVisible()) await page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ }).click();
  await main.click();
  const chat = page.locator('[data-chat-session="gateway-sess_jaeger_chat"]');
  const input = chat.getByRole('combobox', { name: 'Message the agent' });
  await expect(chat.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
  const stop = chat.getByRole('button', { name: 'Stop agent', exact: true });
  const queued = chat.getByRole('region', { name: 'Queued messages' });
  const chatState = () => page.request.get('/api/state').then(response => response.json());
  await input.fill('UI audit: hold this turn for queue controls.');
  await input.press('Enter');
  try {
    await expect.poll(async () => (await chatState()).status).toBe('working');
    await input.fill('Original queued audit message.');
    await chat.getByRole('button', { name: 'Queue message', exact: true }).click();
    await expect(queued).toContainText('Original queued audit message.');
    const edit = queued.getByRole('button', { name: 'Edit', exact: true });
    const field = queued.getByRole('textbox', { name: 'Edit queued message' });
    await edit.click();
    await field.fill('Discarded edit.');
    await queued.getByRole('button', { name: 'Cancel edit' }).click();
    await expect(queued).toContainText('Original queued audit message.');
    await edit.click();
    await field.fill('Updated queued audit message.');
    await queued.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(queued).toContainText('Updated queued audit message.');
    await expect.poll(async () => (await chatState()).chat_queue?.map((message: { text: string }) => message.text)).toEqual(['Updated queued audit message.']);
    await queued.getByRole('button', { name: 'Remove', exact: true }).click();
    await expect(queued).toHaveCount(0);

    await input.fill('Audit steer from queue.');
    await chat.getByRole('button', { name: 'Queue message', exact: true }).click();
    await expect(queued).toContainText('Audit steer from queue.');
    const sent = page.waitForRequest(request => request.url().endsWith('/api/chat/queue') && request.method() === 'POST', { timeout: 4000 });
    await queued.getByRole('button', { name: /Steer/ }).click();
    expect((await sent).postDataJSON()).toMatchObject({ action: 'steer', session: 'gateway-sess_jaeger_chat' });
    await expect(queued).toContainText('Steering at the next model step');
  } finally {
    if (await stop.isVisible()) await stop.click();
  }
});
