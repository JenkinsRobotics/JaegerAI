import { expect, test } from './audit-fixture';

test('Grok Bot native #rooms, #pages, and #routines views render with zero iframes, zero overflow across [390, 768, 1024, 1440], and zero console/page errors', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
    localStorage.setItem('jaeger.theme', 'dark');
  });

  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  // Mock /v1/* team endpoints cleanly so product-test works offline even against lightweight e2e_host
  await page.route('**/v1/rooms', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        rooms: [
          {
            room_id: 'rm_launch',
            slug: 'launch-room',
            name: 'Launch War Room',
            kind: 'group',
            description: 'Coordinate release tasks',
            working_folder: '',
            shared_instructions: '',
            members: ['coder', 'ops'],
            lead_bot_id: 'coder',
            auto_route: true,
            max_rounds: 3,
            max_replies: 10,
            pinned: true,
            updated_at: 1700000000,
            badge: { chat_id: 'rm_launch', latest_rev: 3, read_rev: 1, waiting: 0, unread: 1, dot: 'white' },
          },
        ],
      }),
    });
  });
  await page.route('**/v1/rooms/*/messages', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        messages: [
          {
            entry_id: 'msg_1',
            room_id: 'rm_launch',
            author: 'coder',
            author_kind: 'bot',
            content: 'Build and tests are green.',
            reply_to_id: '',
            reply_to_preview: '',
            reactions: { '✅': ['owner'] },
            round_num: 1,
            created_at: 1700000000,
          },
        ],
      }),
    });
  });
  await page.route('**/v1/pages', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        pages: [
          {
            page_id: 'pg_ops',
            slug: 'ops-dashboard',
            title: 'Ops Dashboard',
            bot_id: 'ops',
            format: 'markdown',
            content: '# Fleet Status\nAll systems green.',
            summary: 'Live ops snapshot',
            version: 2,
            pinned: true,
            created_at: 1700000000,
            updated_at: 1700000010,
          },
        ],
      }),
    });
  });
  await page.route('**/v1/pages/*/revisions', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ok: true, revisions: [{ version: 2, updated_by: 'ops', created_at: 1700000010, bytes: 36 }] }),
    });
  });
  await page.route('**/v1/routines', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        routines: [
          {
            routine_id: 'rtn_1',
            bot_id: 'coder',
            name: 'Morning PR Sweep',
            instruction: 'Scan open PRs',
            trigger_type: 'cron',
            cron_expr: '0 9 * * *',
            interval_s: null,
            folder: '',
            enabled: true,
            progress_note: 'Scanned through PR #412',
            next_run_at: 1700003600,
            last_run_at: 1700000000,
            last_status: 'completed',
          },
        ],
      }),
    });
  });
  await page.route('**/v1/follow-ups', async route => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, follow_ups: [] }) });
  });
  await page.route('**/v1/acp/agents', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        agents: [{ agent_id: 'claude', display_name: 'Claude Code', binary: 'claude', provider_key: 'anthropic', install_hint: 'npm i', available: true, executable: '/usr/local/bin/claude', version: '1.0' }],
      }),
    });
  });
  await page.route('**/v1/models/rests', async route => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, rests: [] }) });
  });
  await page.route('**/v1/sync/*', async route => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, rev: 3, badges: {} }) });
  });

  const checks: Array<{ hash: string; text: string }> = [
    { hash: 'rooms', text: 'Build and tests are green.' },
    { hash: 'pages', text: 'All systems green.' },
    { hash: 'routines', text: 'Morning PR Sweep' },
  ];

  for (const { hash, text } of checks) {
    for (const width of [390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/#${hash}`);
      await expect(page.getByText(text)).toBeVisible({ timeout: 20000 });
      await expect(page.locator('iframe')).toHaveCount(0);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
      expect(overflow, `horizontal overflow on #${hash} at ${width}px`).toBe(false);
    }
  }

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
