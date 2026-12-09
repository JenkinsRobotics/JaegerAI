import { expect, test } from './audit-fixture';

function countOccurrences(haystack: string, needle: string): number {
  if (!needle) return 0;
  let count = 0;
  let idx = 0;
  while ((idx = haystack.indexOf(needle, idx)) !== -1) {
    count++;
    idx += needle.length;
  }
  return count;
}

test.beforeEach(async ({ page }) => {
  await expect.poll(async () => {
    const res = await page.request.get('/api/state').catch(() => null);
    if (!res || !res.ok()) return '';
    const json = await res.json().catch(() => ({}));
    return json.status || '';
  }, { timeout: 15000 }).toBe('ready');
});

test.afterEach(async ({ page }) => {
  await page.request.post('/api/stop', { data: {}, headers: { 'X-Jaeger-Request': '1' } }).catch(() => undefined);
});

test('switching tabs mid-stream is non-blocking and preserves Tab B draft/scroll and Tab A completed stream', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.setViewportSize({ width: 1280, height: 860 });
  await page.goto('/#chat');
  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  const tabs = page.locator('.chat-tabs');
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Prepare Tab A (focus 1) and Tab B (focus 2) before starting the stream.
  const newTabBtn = tabs.getByRole('button', { name: 'New chat tab', exact: true });
  await newTabBtn.click();
  await expect(current).not.toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(250);
  const tabASession = (await current.getAttribute('data-chat-session'))!;
  await editor.fill('UI audit: quick history turn tabA-prep');
  await expect(editor).toHaveValue('UI audit: quick history turn tabA-prep');
  await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
  await current.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Paragraph 1 for UI audit: quick history turn tabA-prep' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  await newTabBtn.click();
  await expect(current).not.toHaveAttribute('data-chat-session', tabASession);
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(250);
  const tabBSession = (await current.getAttribute('data-chat-session'))!;
  await editor.fill('UI audit: quick history turn tabB-prep');
  await expect(editor).toHaveValue('UI audit: quick history turn tabB-prep');
  await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
  await current.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Paragraph 1 for UI audit: quick history turn tabB-prep' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  // Switch back to Tab A and kick off a slow stream (~3.25s).
  const tabABtn = tabs.getByRole('tab', { name: /tabA-prep/ }).first();
  const tabBBtn = tabs.getByRole('tab', { name: /tabB-prep/ }).first();
  await expect(tabABtn).toBeVisible();
  await expect(tabBBtn).toBeVisible();

  await tabABtn.click();
  await expect(current).toHaveAttribute('data-chat-session', tabASession);

  await editor.fill('UI audit: slow stream [delay_ms=65] [chunks=50] [tag=tabA]');
  await expect(editor).toHaveValue('UI audit: slow stream [delay_ms=65] [chunks=50] [tag=tabA]');
  await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
  await current.getByRole('button', { name: 'Send message', exact: true }).click();

  // Wait for streaming in Tab A to begin AND agent status to be actively working.
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Slow Stream Verification (tabA)' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: /Stop/i })).toBeVisible({ timeout: 5000 });

  // Tab B and "+" New chat tab MUST remain enabled mid-stream.
  await expect(tabBBtn).toBeEnabled();
  await expect(newTabBtn).toBeEnabled();

  const switchStart = Date.now();
  await tabBBtn.click();
  await expect(current).toHaveAttribute('data-chat-session', tabBSession, { timeout: 2500 });
  const switchMs = Date.now() - switchStart;
  expect(switchMs).toBeLessThan(1500);

  // Type a draft in Tab B and scroll Tab B slightly up to verify scroll retention.
  const tabBDraft = 'Draft typed in Tab B while Tab A is streaming';
  await editor.fill(tabBDraft);
  const tabBMessages = page.locator('.messages');
  await tabBMessages.evaluate(el => { el.scrollTop = 12; });

  // Visit a non-chat tab (Agent space -> Work board) and return to Chat.
  await page.getByRole('button', { name: 'Agent space section', exact: true }).click();
  await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'board');
  await page.getByRole('button', { name: 'Chat section', exact: true }).click();
  await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'chat');

  // Tab B draft and scroll remain intact.
  await expect(current).toHaveAttribute('data-chat-session', tabBSession);
  await expect(editor).toHaveValue(tabBDraft);
  const restoredScrollTop = await tabBMessages.evaluate(el => el.scrollTop);
  expect(restoredScrollTop).toBe(12);

  // Return to Tab A and verify its background stream finished with 0 dropped or duplicate tokens.
  await tabABtn.click();
  await expect(current).toHaveAttribute('data-chat-session', tabASession);
  const completedMsg = page.locator('.messages .exchange .msg.assistant', { hasText: 'SLOW_STREAM_END_MARKER (tabA)' });
  await expect(completedMsg).toBeVisible({ timeout: 30000 });

  const fullText = (await completedMsg.innerText()) || '';
  expect(countOccurrences(fullText, 'Slow Stream Verification (tabA)')).toBe(1);
  expect(countOccurrences(fullText, 'SLOW_STREAM_END_MARKER (tabA)')).toBe(1);
  expect(fullText).toContain('Slow stream section 8 (tabA)');
  expect(fullText).toContain("return 'tabA'");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
