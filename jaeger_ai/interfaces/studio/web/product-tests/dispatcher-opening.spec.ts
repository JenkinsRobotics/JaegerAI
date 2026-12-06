import { expect, test } from '@playwright/test';
import type { Conversation, State } from '../src/types';

test('dispatcher history and drafting appear before the session switch finishes', async ({ page }) => {
  const main = 'gateway-sess_jaeger_chat';
  const coder = 'gateway-sess_bot_coder';
  const draftText = 'Draft for the dispatcher';
  let selected = coder;
  let switches = 0;
  let finishSwitch!: () => void;
  const switchGate = new Promise<void>(resolve => { finishSwitch = resolve; });
  await page.route('**/api/chat/main', async route => {
    switches++;
    await switchGate;
    selected = main;
    await route.fulfill({ json: { ok: true } });
  });
  await page.route('**/api/state', async route => {
    const response = await route.fetch();
    const state: State = await response.json();
    await route.fulfill({ response, json: { ...state, session: selected, status: 'ready', queued: 0 } });
  });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const value: Conversation = await response.json();
    await route.fulfill({ response, json: {
      ...value,
      state: { ...value.state, session: selected, status: 'ready', queued: 0 },
      history: selected === main ? [{ id: 8, user: 'Saved prompt', answer: 'Saved reply', outcome: 'completed' }] : [],
      conversations: [
        { id: main, title: 'Jaeger Chat', created: 1, updated: 1, turns: 1 },
        { id: coder, title: 'Coder · Direct', created: 1, updated: 1, turns: 0 },
      ],
    } });
  });
  await page.route('**/v1/sessions/sess_jaeger_chat/messages?page=latest', route => route.fulfill({ json: {
    messages: [{ id: 8, role: 'assistant', content: 'Saved reply' }],
  } }));
  await page.setViewportSize({ width: 565, height: 724 });
  await page.goto('/#chat');
  await expect(page.getByRole('tab', { name: 'Coder · Direct' })).toBeVisible();
  await page.getByRole('button', { name: 'Show the left panel' }).click();
  await page.getByRole('button', { name: /\(Main\).*Continuous thread/ }).click();

  try {
    await expect(page.getByRole('log', { name: 'Recent dispatcher messages' })).toContainText('Saved reply');
    const previewDraft = page.getByRole('textbox', { name: 'Draft a message to the dispatcher' });
    await expect(previewDraft).toBeInViewport();
    await previewDraft.fill(draftText);
    await expect(page.getByRole('button', { name: 'Send message' })).toHaveCount(0);
  } finally {
    finishSwitch();
  }
  await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Saved reply');
  await expect(page.getByRole('combobox', { name: 'Message the agent' })).toHaveValue(draftText);
  await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
  await page.getByRole('button', { name: 'Close all chat tabs', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('tab')).toHaveCount(0);
  await page.getByRole('button', { name: 'Open Main Chat', exact: true }).click();
  await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Saved reply');
  expect(switches).toBe(1);
  await page.getByRole('button', { name: 'Close the tab Jaeger Chat' }).click();
  await expect(page.getByRole('heading', { name: 'No chats open' })).toBeVisible();
});

test('a direct chat reflects Gateway work and reads the reply without reopening', async ({ page }) => {
  const coder = 'gateway-sess_bot_coder';
  let presence: 'idle' | 'working' = 'idle';
  let settled = false;
  await page.route('**/v1/bots', route => route.fulfill({ json: { bots: [{
    bot_id: 'coder', name: 'Coder', role: 'Engineering', color: '#38bdf8', presence,
    status_line: 'Reviewing the release checklist', waiting_count: 0, message_count: settled ? 2 : 0,
    last_activity_at: settled ? 2 : 1,
  }] } }));
  await page.route('**/api/state', async route => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), session: coder, status: 'ready', queued: 0 } });
  });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const value: Conversation = await response.json();
    await route.fulfill({ response, json: {
      ...value,
      state: { ...value.state, session: coder, status: 'ready', queued: 0 },
      history: settled ? [{ id: 3, user: 'Dispatcher: Review checklist', answer: 'Review complete.', outcome: 'completed' }] : [],
      conversations: [{ id: coder, title: 'Coder · Direct', created: 1, updated: 1, turns: settled ? 1 : 0 }],
    } });
  });
  await page.goto('/#chat');
  const status = page.getByRole('status', { name: 'Coder work status' });
  await expect(status).toContainText('Idle');
  presence = 'working';
  await expect(status).toContainText('Working · Reviewing the release checklist');
  presence = 'idle';
  settled = true;
  await expect(status).toContainText('Idle');
  await expect(page.getByRole('log', { name: 'Conversation', exact: true })).toContainText('Review complete.');
});
