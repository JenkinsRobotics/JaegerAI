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

test('50-token incremental streaming renders smoothly with zero duplicates, blank flashes, selection loss, or historical-row churn', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.goto('/#chat');
  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Isolate in a fresh focus tab so history starts clean.
  await page.locator('.chat-tabs').getByRole('button', { name: 'New chat tab', exact: true }).click();
  await expect(current).not.toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
  await expect(editor).toBeEditable();

  const sendQuickTurn = async (prompt: string) => {
    await editor.fill(prompt);
    await expect(current.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled({ timeout: 10000 });
    await editor.press('Enter');
    await expect(page.locator('.messages .exchange .msg.assistant').filter({ hasText: `Paragraph 1 for ${prompt}` })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  };

  await sendQuickTurn('UI audit: quick history turn 1');
  await sendQuickTurn('UI audit: quick history turn 2');

  const exchanges = page.locator('.messages .exchange');
  await expect(exchanges).toHaveCount(2);

  // Attach DOM observer over historical rows and the upcoming streaming row.
  await page.evaluate(() => {
    const messagesEl = document.querySelector('.messages');
    const historicalNodes = Array.from(document.querySelectorAll('.messages .exchange'));
    const state = {
      historicalNodes,
      historicalMutations: 0,
      blankFlashes: 0,
      emptyCodeFenceFlashes: 0,
      peakLiveLen: 0,
      observer: null as MutationObserver | null,
    };
    const historicalSet = new Set<Node>(historicalNodes);
    const isInHistorical = (node: Node | null): boolean => {
      let cur: Node | null = node;
      while (cur) {
        if (historicalSet.has(cur)) return true;
        cur = cur.parentNode;
      }
      return false;
    };
    const observer = new MutationObserver(records => {
      for (const rec of records) {
        if (isInHistorical(rec.target)) {
          state.historicalMutations++;
        }
      }
      const allExchanges = Array.from(document.querySelectorAll('.messages .exchange'));
      if (allExchanges.length > historicalNodes.length) {
        const liveAssistant = allExchanges[allExchanges.length - 1]?.querySelector('.msg.assistant');
        if (liveAssistant) {
          const textLen = (liveAssistant.textContent || '').trim().length;
          if (state.peakLiveLen >= 20 && (textLen === 0 || textLen < state.peakLiveLen * 0.5)) {
            state.blankFlashes++;
          }
          if (textLen > state.peakLiveLen) state.peakLiveLen = textLen;
          for (const code of Array.from(liveAssistant.querySelectorAll('pre > code'))) {
            if ((code.textContent || '').trim() === '') {
              state.emptyCodeFenceFlashes++;
            }
          }
        }
      }
    });
    if (messagesEl) {
      observer.observe(messagesEl, { childList: true, subtree: true, characterData: true });
    }
    state.observer = observer;
    Object.assign(window, { __streamingProbe: state });
  });

  await editor.fill('UI audit: stream 50 tokens');
  await editor.press('Enter');

  // Wait until early streaming markdown blocks appear, before stream finishes.
  const leadParagraph = page.locator('.messages .exchange').last().locator('.msg.assistant p', { hasText: 'Initial lead paragraph' });
  await expect(leadParagraph).toBeVisible({ timeout: 20000 });

  // Select a phrase inside the settled lead paragraph mid-stream and verify selection survives remaining tokens.
  const selectedMidStream = await page.evaluate(() => {
    const exchanges = document.querySelectorAll('.messages .exchange');
    const lastAssistant = exchanges[exchanges.length - 1]?.querySelector('.msg.assistant');
    const p = Array.from(lastAssistant?.querySelectorAll('p') ?? []).find(el => el.textContent?.includes('Initial lead paragraph'));
    if (!p || !p.firstChild) return '';
    const range = document.createRange();
    range.selectNodeContents(p);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
    return sel?.toString() ?? '';
  });
  expect(selectedMidStream).toContain('Initial lead paragraph');

  // Wait for 50-token stream completion.
  const endMarker = page.locator('.messages .exchange .msg.assistant', { hasText: 'STREAM_50_END_MARKER' });
  await expect(endMarker).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  const selectionAfter = await page.evaluate(() => window.getSelection()?.toString() ?? '');
  expect(selectionAfter).toContain('Initial lead paragraph');

  const probe = await page.evaluate(() => {
    const s = Reflect.get(window, '__streamingProbe') as {
      historicalNodes: HTMLElement[];
      historicalMutations: number;
      blankFlashes: number;
      emptyCodeFenceFlashes: number;
      observer: MutationObserver | null;
    };
    s.observer?.disconnect();
    return {
      allConnected: s.historicalNodes.every(el => el.isConnected),
      historicalMutations: s.historicalMutations,
      blankFlashes: s.blankFlashes,
      emptyCodeFenceFlashes: s.emptyCodeFenceFlashes,
    };
  });

  expect(probe.allConnected).toBe(true);
  expect(probe.historicalMutations).toBe(0);
  expect(probe.blankFlashes).toBe(0);
  expect(probe.emptyCodeFenceFlashes).toBe(0);

  const finalExchange = page.locator('.messages .exchange').last();
  const assistant = finalExchange.locator('.msg.assistant');
  await expect(assistant.locator('h2', { hasText: 'Streaming Smoothness Verification' })).toHaveCount(1);
  await expect(assistant.locator('ul li')).toHaveCount(3);
  await expect(assistant.locator('pre code', { hasText: 'compute_stream_checksum' })).toHaveCount(1);
  await expect(assistant.locator('table')).toHaveCount(1);
  await expect(assistant.locator('a[href="https://example.com/jaeger-docs"]')).toHaveCount(1);
  await expect(finalExchange.locator('.inline-activity')).toContainText('1 tool call');

  const finalText = (await assistant.innerText()) || '';
  expect(countOccurrences(finalText, 'STREAM_50_END_MARKER')).toBe(1);
  expect(countOccurrences(finalText, 'Streaming Smoothness Verification')).toBe(1);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
