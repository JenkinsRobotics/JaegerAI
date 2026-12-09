import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

test('Jobs & Review captures a task, imports a synthetic list, saves a review and records valid focus', async ({ page }) => {
  const item = { kind: 'capture', source_id: '', title: '', state: 'inbox', area: '', need: '', next_action: '',
    due: '', risk: '', project: '', reviewed_at: null as number | null };
  const items: typeof item[] = [];
  const focus: { area: string; need: string; minutes: number; recorded_at: number }[] = [];
  const coaching = { style: 'guided', areas: ['Audit area'], instructions: '', reviewed_at: null };
  const writes: Array<Record<string, unknown>> = [];
  await page.route('**/v1/work/review', route => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      writes.push(body);
      if (body.action === 'capture') {
        items.push({ ...item, source_id: body.source_id, title: body.title });
      }
      if (body.action === 'review') {
        Object.assign(items[0], body, { reviewed_at: 1 });
      }
      if (body.action === 'focus') {
        focus.push({ area: items[0].area, need: items[0].need, minutes: body.minutes, recorded_at: Date.now() / 1000 });
      }
    }
    return route.fulfill({ json: { ok: true, items, focus, coaching } });
  });
  await page.route('**/v1/work/apple-reminders*', route => {
    const list = new URL(route.request().url()).searchParams.get('list');
    return route.fulfill({ json: list
      ? { ok: true, reminders: [{ id: 'fixture-reminder', title: 'Synthetic reminder' }] }
      : { ok: true, lists: ['Synthetic reminders'] } });
  });
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#ai-assignments');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await frame.getByRole('tab', { name: /Jobs & Review/ }).click();
  const review = frame.getByRole('region', { name: 'Life and work', exact: true });
  const capture = review.getByRole('button', { name: 'Capture', exact: true });
  await expect(capture).toBeDisabled();
  await review.getByRole('textbox', { name: 'Capture a thought or task' }).fill('Review the isolated report');
  await capture.click();
  const entry = review.getByRole('button', { name: /Review the isolated report/ });
  await expect(entry).toBeVisible();
  await review.getByRole('button', { name: 'Choose an Apple Reminders list' }).click();
  await selectAuditedOption(review.getByRole('combobox', { name: 'Apple Reminders list' }), 'Synthetic reminders');
  await expect(review.getByRole('button', { name: /Synthetic reminder/ })).toBeVisible();
  await entry.click();
  const editor = review.getByRole('form', { name: 'Review a work item' });
  await editor.getByPlaceholder('Start with a verb').fill('Read the synthetic result');
  await selectAuditedOption(editor.getByRole('combobox', { name: 'What should happen to it?' }), 'next');
  await selectAuditedOption(editor.getByRole('combobox', { name: 'Which part of life does it belong to?' }), 'Audit area');
  await selectAuditedOption(editor.getByRole('combobox', { name: 'Why does it matter? (Optional)' }), 'mastery');
  await editor.getByPlaceholder('Example: Housing paperwork expires').fill('Fixture risk');
  await editor.getByRole('button', { name: 'Save review' }).click();
  await expect(review.getByRole('status').filter({ hasText: 'Review saved.' })).toBeVisible();
  const log = editor.getByRole('button', { name: 'Log focus' });
  const minutes = editor.getByRole('spinbutton', { name: 'Focus minutes' });
  await minutes.fill('1441');
  await log.click();
  await expect(minutes).toBeFocused({ timeout: 2000 });
  expect(writes.filter(write => write.action === 'focus')).toHaveLength(0);
  await minutes.fill('25');
  const date = editor.getByLabel('Focus date');
  const today = await date.inputValue();
  await date.fill('2099-01-01');
  await log.click();
  await expect(date).toBeFocused({ timeout: 2000 });
  expect(writes.filter(write => write.action === 'focus')).toHaveLength(0);
  await date.fill(today);
  await log.click();
  await expect(review.getByRole('status').filter({ hasText: 'Focus recorded' })).toBeVisible();
  expect(writes.find(write => write.action === 'focus')).toMatchObject({ minutes: 25, source_id: items[0].source_id });
  await selectAuditedOption(review.getByRole('combobox', { name: 'Focus period' }), '7');
  await expect(review.getByRole('list', { name: 'Recorded time by life area' })).toContainText('25 min');
});

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Weekly review retains a refused draft and uses the selected coaching style on ${target} at ${width}px`, async ({ page }, info) => {
    const coaching = { style: 'guided', areas: ['Audit area'], instructions: '', reviewed_at: null as number | null };
    const reviewedItems: object[] = [];
    const attempts: unknown[] = [];
    await page.route('**/v1/work/review', route => {
      if (route.request().method() === 'POST') {
        const payload = route.request().postDataJSON();
        attempts.push(payload);
        if (attempts.length === 1) {
          return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture declined the review.' } });
        }
        Object.assign(coaching, { style: payload.style, areas: payload.areas, instructions: payload.instructions, reviewed_at: 1 });
      }
      return route.fulfill({ json: { ok: true, items: reviewedItems, focus: [], coaching } });
    });
    let sent = 0;
    await page.route('**/api/chat', route => {
      if (route.request().method() !== 'POST') return route.continue();
      sent++;
      return route.abort();
    });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.goto('/#chat');
    const main = page.locator('[data-chat-session="gateway-sess_jaeger_chat"]');
    await expect(main.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
    const composer = main.getByRole('combobox', { name: 'Message the agent' });
    await composer.fill('Keep this unsent conversation draft');
    await expect(composer).toHaveValue('Keep this unsent conversation draft');
    await page.goto('/#' + target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await frame.getByRole('tab', { name: 'Jobs & Review' }).click();
    const review = frame.getByRole('region', { name: 'Life and work', exact: true });
    const weekly = review.getByRole('button', { name: 'Weekly review', exact: true });
    await weekly.click();
    const form = review.getByRole('form', { name: 'Weekly review' });
    const address = await form.evaluate(() => location.pathname + location.search);
    const report = [{ route: target, frame: address, state: 'Weekly coaching preferences and draft controls', controls: await inventoryControls(form) }];
    await form.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(form).toHaveCount(0);
    await weekly.click();
    const style = form.getByRole('combobox', { name: 'Coaching style' });
    const instructions = form.getByRole('textbox', { name: /What should Jaeger do differently/ });
    const areas = form.getByRole('textbox', { name: /Your life areas/ });
    const save = form.getByRole('button', { name: 'Save weekly review' });
    await selectAuditedOption(style, 'brief');
    await instructions.fill('Use synthetic examples.');
    await areas.fill(' Audit area \n\nLearning ');
    await save.click();
    await expect(review.getByRole('alert')).toHaveText('Fixture declined the review.');
    await expect(style).toHaveValue('brief');
    await expect(instructions).toHaveValue('Use synthetic examples.');
    await expect(areas).toHaveValue(' Audit area \n\nLearning ');
    await save.click();
    await expect(review.getByRole('status').filter({ hasText: 'Weekly review and coaching preferences saved.' })).toBeVisible();
    expect(attempts).toEqual(Array.from({ length: 2 }, () => ({
      action: 'coaching', style: 'brief', instructions: 'Use synthetic examples.', reviewed: true, areas: ['Audit area', 'Learning'],
    })));

    await weekly.click();
    await expect(style).toHaveValue('brief');
    await selectAuditedOption(style, 'adaptive');
    await form.getByRole('button', { name: 'Draft a coaching chat' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'chat');
    await expect(composer).toHaveValue(/^Keep this unsent conversation draft\n\n[\s\S]*Use one short worked example when helpful\.\nMy teaching preference: Use synthetic examples\.$/, { timeout: 2500 });
    const firstDraft = await composer.inputValue();
    reviewedItems.push(...[1, 2, 3].map(i => ({
      kind: 'capture', source_id: `reviewed-${i}`, title: `Reviewed fixture item ${i}`, reviewed_at: 1,
      state: 'done', due: '', area: '', need: '', next_action: '', risk: '', project: '',
    })));
    coaching.style = 'guided';
    await page.goto('/#' + target);
    await frame.getByRole('tab', { name: 'Jobs & Review' }).click();
    await weekly.click();
    await expect(style).toHaveValue('guided');
    await selectAuditedOption(style, 'adaptive');
    await form.getByRole('button', { name: 'Draft a coaching chat' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'chat');
    await expect.poll(async () => (await composer.inputValue()).slice(firstDraft.length)).toMatch(
      /^\n\n[\s\S]*Keep prompts brief\.\nMy teaching preference: Use synthetic examples\.$/,
    );
    expect(sent).toBe(0);
    expect(attempts).toHaveLength(2);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
