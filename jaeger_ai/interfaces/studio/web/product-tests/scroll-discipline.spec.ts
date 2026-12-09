import { expect, test } from './audit-fixture';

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
  await expect.poll(async () => {
    const res = await page.request.get('/api/state').catch(() => null);
    if (!res || !res.ok()) return 'ready';
    const json = await res.json().catch(() => ({}));
    return json.status || '';
  }, { timeout: 15000 }).toBe('ready');
});

test('scrolling up 300px via mouse wheel mid-stream anchors scrollTop within 2px and surfaces Jump to latest', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/#chat');
  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Open a fresh focus tab so we have deterministic scroll height.
  await page.locator('.chat-tabs').getByRole('button', { name: 'New chat tab', exact: true }).click();
  await expect(current).not.toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(250);
  await expect(editor).toBeEditable();

  for (const tag of ['1', '2']) {
    const prompt = `UI audit: quick history turn ${tag}`;
    await editor.fill(prompt);
    await expect(editor).toHaveValue(prompt);
    const sendBtn = current.getByRole('button', { name: 'Send message', exact: true });
    await expect(sendBtn).toBeEnabled({ timeout: 10000 });
    await sendBtn.click();
    await expect(page.locator('.messages .exchange .msg.assistant').filter({ hasText: `Paragraph 1 for ${prompt}` })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  }

  const messages = page.locator('.messages');
  await expect.poll(() => messages.evaluate(el => el.scrollHeight - el.clientHeight)).toBeGreaterThan(250);

  // Start a slow 50-token stream (~65ms spacing = ~3.25s).
  await editor.fill('UI audit: slow stream [delay_ms=65] [chunks=50] [tag=scroll]');
  await editor.press('Enter');

  // Wait until streaming has visibly started, while the end marker has not arrived yet.
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Slow Stream Verification (scroll)' })).toBeVisible({ timeout: 20000 });

  const box = await messages.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await page.mouse.wheel(0, -400);
  await page.waitForTimeout(80);

  // Confirm wheel moved viewport meaningfully away from the bottom (fails RED if streaming scrollIntoView immediately yanks back down).
  const initialDistFromBottom = await messages.evaluate(el => (el.scrollHeight - el.clientHeight) - el.scrollTop);
  expect(initialDistFromBottom, 'viewport was yanked back toward bottom immediately after scrolling up mid-stream').toBeGreaterThan(120);
  const anchoredScrollTop = await messages.evaluate(el => el.scrollTop);

  // Stream 30+ more tokens while observing that scrollTop is never yanked to the bottom.
  let maxDriftDuringStream = 0;
  for (let i = 0; i < 12; i++) {
    await page.waitForTimeout(150);
    const curTop = await messages.evaluate(el => el.scrollTop);
    maxDriftDuringStream = Math.max(maxDriftDuringStream, Math.abs(curTop - anchoredScrollTop));
  }

  const jumpBtn = page.getByRole('button', { name: /Jump to latest/i });
  await expect(jumpBtn).toBeVisible({ timeout: 5000 });

  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'SLOW_STREAM_END_MARKER (scroll)' })).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  const finalScrollTop = await messages.evaluate(el => el.scrollTop);
  expect(maxDriftDuringStream).toBeLessThanOrEqual(2);
  expect(Math.abs(finalScrollTop - anchoredScrollTop)).toBeLessThanOrEqual(2);

  await jumpBtn.click();
  await expect.poll(() => messages.evaluate(el => (el.scrollHeight - el.clientHeight) - el.scrollTop)).toBeLessThanOrEqual(4);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test('Show earlier history and StudioTopicRail keep viewport anchored on revealed target turns', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
  expect(reset.ok()).toBe(true);
  const fresh = await page.request.post('/api/chat/fresh-topic', {
    data: { session: 'gateway-sess_jaeger_chat' },
    headers: { 'X-Jaeger-Request': '1' },
  });
  expect(fresh.ok()).toBe(true);

  await page.goto('/#chat');
  const main = 'gateway-sess_jaeger_chat';
  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  await expect(current).toHaveAttribute('data-chat-session', main);
  await expect(editor).toBeEditable({ timeout: 30000 });

  for (const tag of ['alpha', 'beta', 'gamma']) {
    const prompt = `UI audit: quick history turn ${tag}`;
    await editor.fill(prompt);
    await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
    await editor.press('Enter');
    await expect(page.locator('.messages .exchange .msg.assistant').filter({ hasText: `Paragraph 1 for ${prompt}` })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  }

  // Reload so Main Chat initializes foldTurnId at turn 'gamma', placing alpha/beta/gamma behind "Show earlier history".
  await page.reload();
  await expect(current).toHaveAttribute('data-chat-session', main);
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Add a tall live turn so hasLiveTurns is true when "Show earlier history" is clicked.
  await editor.fill('UI audit: quick history turn live');
  await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
  await editor.press('Enter');
  await expect(page.locator('.messages .exchange .msg.assistant').filter({ hasText: 'Paragraph 1 for UI audit: quick history turn live' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  const earlierBtn = page.getByRole('button', { name: /Show earlier history/i });
  await expect(earlierBtn).toBeVisible();
  await earlierBtn.click();

  // Viewport must NOT be yanked down to the bottom of the live turn; earlier turn alpha should be reachable/in-view when selected.
  const messages = page.locator('.messages');
  await expect(page.locator('.messages .exchange', { hasText: 'UI audit: quick history turn alpha' })).toBeVisible();
  const yankedToBottom = await messages.evaluate(el => (el.scrollHeight - el.clientHeight) - el.scrollTop <= 4);
  expect(yankedToBottom).toBe(false);

  // Jump via StudioTopicRail to the earliest turn and then to the revealed alpha turn, confirming each enters the viewport.
  const rail = page.getByRole('slider', { name: 'Smart checkpoints' });
  await rail.focus();
  await rail.press('Home');
  await rail.press('Enter');
  await expect(page.locator('.messages .exchange').first()).toBeInViewport();

  const totalCheckpoints = Number(await rail.getAttribute('aria-valuemax')) || 1;
  await rail.press('Home');
  for (let i = 0; i < totalCheckpoints; i++) {
    const label = (await rail.getAttribute('aria-valuetext')) ?? '';
    if (label.includes('alpha')) break;
    await rail.press('ArrowDown');
  }
  await expect(rail).toHaveAttribute('aria-valuetext', /alpha/);
  await rail.press('Enter');
  await expect(page.locator('.messages .exchange', { hasText: 'UI audit: quick history turn alpha' }).first()).toBeInViewport();
});
