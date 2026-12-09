import { expect, test } from './audit-fixture';

const entry = (id: string, content: string) => ({ entry_id: id, scope: 'global', subject: 'audit', content, importance: 0.5, recall_count: 0 });
const learn = '**/v1/memory/learning*';
const facts = '**/v1/memory/facts';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
});

test('Memory search keeps the latest result when an earlier response arrives late', async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let oldFinished!: () => void;
  const oldResponse = new Promise<void>(resolve => { oldFinished = resolve; });
  const baseline = entry('base', 'Baseline fixture memory');
  const old = entry('old', 'Old search result');
  const latest = entry('latest', 'Latest search result');
  const queries: string[] = [];
  await page.route(learn, async route => {
    const query = new URL(route.request().url()).searchParams.get('q');
    if (query) queries.push(query);
    if (query === 'old') {
      await gate;
      try {
        await route.fulfill({ json: { entries: [old] } });
      } finally {
        oldFinished();
      }
    } else {
      await route.fulfill({ json: { entries: query === 'latest' ? [latest] : [baseline] } });
    }
  });
  await page.route(facts, route => route.fulfill({ json: { facts: [] } }));
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto('/#ai-memory');
  const frame = page.frameLocator('.ai-feature iframe');
  await expect(frame.getByText(baseline.content)).toBeVisible();
  const search = frame.getByPlaceholder('Recall search...');
  try {
    await search.fill('old');
    await expect.poll(() => queries.includes('old')).toBe(true);
    await search.fill('latest');
    await expect(frame.getByText(latest.content)).toBeVisible();
  } finally {
    release();
  }
  await oldResponse;
  // Allow an obsolete client update to render after the delayed response.
  await new Promise(resolve => setTimeout(resolve, 250));
  await expect(frame.getByText(latest.content)).toBeVisible({ timeout: 1000 });
  await expect(frame.getByText(old.content)).toHaveCount(0);
  await search.clear();
  await expect(frame.getByText(baseline.content)).toBeVisible();
});

test('Memory keeps a rejected forget visible and removes the complete confirmed cascade', async ({ page }) => {
  const remembered = entry('retained', 'Retained fixture memory');
  const related = entry('related', 'Related fixture memory');
  let forgotten = false;
  let permitForget = false;
  await page.route(learn, route => route.fulfill({ json: { entries: forgotten ? [] : [remembered, related] } }));
  await page.route(facts, route => route.fulfill({ json: { facts: [] } }));
  await page.route('**/v1/memory/learning/retained?cascade=true', route => {
    forgotten = permitForget;
    return route.fulfill({ status: forgotten ? 200 : 409, json: forgotten
      ? { ok: true, removed: [remembered.entry_id, related.entry_id] } : { error: 'Fixture memory is protected.' } });
  });
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#ai-memory');
  const frame = page.frameLocator('.ai-feature iframe');
  const forget = frame.locator('.jg-list-row').filter({ hasText: remembered.content }).getByRole('button', { name: 'Forget', exact: true });
  await forget.click();
  await expect(frame.getByRole('alert').filter({ hasText: 'Fixture memory is protected.' })).toBeVisible({ timeout: 2500 });
  await expect(frame.getByText(remembered.content)).toBeVisible();
  await expect(frame.getByText(related.content)).toBeVisible();
  permitForget = true;
  await forget.click();
  await expect(frame.getByText(remembered.content)).toHaveCount(0);
  await expect(frame.getByText(related.content)).toHaveCount(0);
  await expect(frame.getByText('No learned memories matched')).toBeVisible();
});

test('Memory retains the fact draft after rejection and clears it after saving', async ({ page }) => {
  let saved = false;
  let permitSave = false;
  const posted: unknown[] = [];
  await page.route(learn, route => route.fulfill({ json: { entries: [] } }));
  await page.route(facts, route => {
    if (route.request().method() === 'POST') {
      posted.push(route.request().postDataJSON());
      saved = permitSave;
      return route.fulfill({ status: saved ? 200 : 503, json: saved ? { ok: true } : { error: 'Fixture fact could not be saved.' } });
    }
    return route.fulfill({ json: { facts: saved ? [{ subject: 'user', key: 'audit_color', value: 'violet' }] : [] } });
  });
  await page.goto('/#ai-memory');
  const frame = page.frameLocator('.ai-feature iframe');
  const key = frame.getByPlaceholder('Fact key');
  const value = frame.getByPlaceholder('Fact value');
  await key.fill(' audit_color ');
  await value.fill(' violet ');
  await frame.getByRole('button', { name: 'Remember', exact: true }).click();
  await expect(frame.getByRole('alert').filter({ hasText: 'Fixture fact could not be saved.' })).toBeVisible({ timeout: 2500 });
  await expect(key).toHaveValue(' audit_color ');
  await expect(value).toHaveValue(' violet ');
  permitSave = true;
  await frame.getByRole('button', { name: 'Remember', exact: true }).click();
  await expect(frame.getByText('violet', { exact: true })).toBeVisible();
  await expect(key).toHaveValue('');
  await expect(value).toHaveValue('');
  expect(posted).toEqual([{ key: 'audit_color', value: 'violet' }, { key: 'audit_color', value: 'violet' }]);
});
