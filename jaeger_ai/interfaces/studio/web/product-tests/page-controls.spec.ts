import { expect, nativeFeature, test } from './audit-fixture';
import { readFile } from 'node:fs/promises';
import { SETTINGS_ITEMS } from '../src/settings/catalog';

test('settings search and every landing-page link reach the selected settings page', async ({ page }) => {
  await page.goto('/#settings-home');
  const search = page.getByRole('searchbox', { name: 'Search all settings' });
  await search.fill('no matching UI audit settings');
  await expect(page.getByText('No matching settings.')).toBeVisible();
  for (const item of SETTINGS_ITEMS) {
    await test.step(item.label, async () => {
      await search.fill(item.hint);
      const link = page.locator(`.settings-links a[href="#${item.id}"]`);
      await expect(link).toBeVisible();
      await link.click();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', item.id);
      await page.goBack();
      await expect(search).toBeVisible();
    });
  }
});

test('data settings export downloads and confirm or cancel changes against synthetic data', async ({ page }) => {
  const savedSettings = { agent: { temperature: 0.25 } };
  let imported: unknown;
  await page.route('**/api/settings', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    imported = route.request().postDataJSON();
    await route.fulfill({ json: { ok: true } });
  });
  await page.goto('/#data-settings');
  for (const [label, filename] of [
    ['Export settings', 'jaeger-agent-settings.json'],
    ['Export conversation data', 'jaeger-agent-export.json'],
  ]) {
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 5000 }),
      page.getByRole('button', { name: label, exact: true }).click(),
    ]);
    expect(download.suggestedFilename()).toBe(filename);
    expect(JSON.parse(await readFile(await download.path(), 'utf8'))).toBeTruthy();
  }
  const editor = page.getByRole('textbox', { name: 'Settings JSON' });
  const apply = page.getByRole('button', { name: 'Import & apply' });
  await expect(apply).toBeDisabled();
  await editor.fill(JSON.stringify(savedSettings));
  page.once('dialog', dialog => dialog.dismiss());
  await apply.click();
  expect(imported).toBeUndefined();
  await expect(editor).toHaveValue(JSON.stringify(savedSettings));
  page.once('dialog', dialog => dialog.accept());
  await apply.click();
  await expect(page.getByRole('status').filter({ hasText: 'Settings imported' })).toBeVisible();
  expect(imported).toEqual(savedSettings);
  await expect(editor).toHaveValue('');
});

test('Office opens the Agent Logs and each log filter selects its own feed', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'off'));
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const experience = nativeFeature(page);
  await experience.locator('summary').filter({ hasText: 'Activity & system' }).click({ timeout: 30000 });
  await experience.getByRole('button', { name: /^All Logs/ }).click({ timeout: 30000 });
  await expect(experience.getByRole('heading', { name: 'Agent Logs & Feeds' })).toBeVisible();
  await expect(page).toHaveURL(/#ai-logs$/, { timeout: 3000 });
  await page.reload();
  await expect(experience.getByRole('heading', { name: 'Agent Logs & Feeds' })).toBeVisible();

  const feeds = experience.getByRole('tablist', { name: 'Log feeds' });
  for (const name of [/^Agent-to-Agent/, /^Worker Runs/, /^Autonomy Journal/, /^Check-Backs/, /^All Feeds/]) {
    const feed = feeds.getByRole('tab', { name });
    await feed.click();
    await expect(feed).toHaveAttribute('aria-selected', 'true');
    await expect(feeds.getByRole('tab', { selected: true })).toHaveCount(1);
  }

  const [refresh] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/v1/autonomy/board'),
    experience.getByRole('button', { name: 'Refresh', exact: true }).click(),
  ]);
  expect(refresh.ok()).toBe(true);
  await experience.getByRole('button', { name: 'Open Office & Queue' }).click();
  await expect(page).toHaveURL(/#ai-assignments$/);
  const sections = experience.getByRole('tablist', { name: 'Work sections' });
  for (const name of [/^Autonomy & Grants/, /^Jobs & Review/, /^Mission Control/]) {
    const tab = sections.getByRole('tab', { name });
    await tab.click();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
  }
});

test('embedded loading status clears when switching through Sub-agents and Office', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'off'));
  await page.goto('/#goals');
  for (const id of ['subagents', 'ai-office', 'ai-logs', 'subagents']) {
    await page.goto(`/#${id}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', id);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await expect(frame.locator('.lo-shell, .work-view, .jg-ushell, .jg-ushell__main').first()).toBeVisible();
    await expect(page.locator('.ai-feature .ai-loading')).toHaveCount(0);
  }
});

test('first-run setup can be finished or skipped in the embedded workspace', async ({ page }) => {
  let completed = false;
  let submitted: unknown;
  await page.setViewportSize({ width: 565, height: 900 });
  await page.route('**/v1/onboarding/status', route => route.fulfill({ json: { completed, droid_available: false } }));
  await page.route('**/v1/onboarding/complete', async route => {
    submitted = route.request().postDataJSON();
    completed = true;
    await route.fulfill({ json: { ok: true, completed: true, identity: { owner_name: 'Audit Owner', ai_name: 'Audit Assistant' } } });
  });
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const workspace = nativeFeature(page);
  const setup = workspace.getByRole('dialog', { name: 'Jaeger Day-1 Awakening Setup' });
  await page.goto('/#ai-tools');
  await setup.getByRole('button', { name: 'Skip for now' }).click();
  await expect(setup).toBeHidden();
  await page.reload();
  await expect(workspace.getByRole('region', { name: /^Registered tools/ }).locator('summary').first()).toBeVisible();
  await expect(setup).toBeHidden();
  expect(submitted).toBeUndefined();
  await page.evaluate(() => localStorage.removeItem('jaeger.onboarding.dismissed'));
  await page.reload();
  await expect(setup.getByRole('button', { name: 'Back' })).toBeDisabled();
  await setup.getByRole('textbox', { name: 'Owner name' }).fill('Audit Owner');
  await setup.getByRole('textbox', { name: 'Assistant name' }).fill('Audit Assistant');
  await setup.getByRole('textbox', { name: 'Mission' }).fill('Exercise the setup controls');
  await setup.getByRole('textbox', { name: 'First goal' }).fill('Verify the workspace');
  await setup.getByRole('button', { name: 'Next' }).click();
  await setup.getByRole('button', { name: 'Back' }).click();
  await expect(setup.getByRole('textbox', { name: 'Owner name' })).toHaveValue('Audit Owner');
  await setup.getByRole('button', { name: 'Next' }).click();
  for (const [label, value] of [['Primary model', 'audit-primary'], ['Background model', 'audit-background'], ['Vision model', 'audit-vision'], ['Fallback model', 'audit-fallback']]) {
    await setup.getByLabel(label).fill(value);
  }
  await setup.getByRole('button', { name: 'Next' }).click();
  await setup.getByRole('checkbox', { name: /^Allow gentle autonomous/ }).uncheck();
  await setup.getByRole('button', { name: 'Finish Setup' }).click();
  await expect(setup).toBeHidden();
  expect(submitted).toMatchObject({
    owner_name: 'Audit Owner', ai_name: 'Audit Assistant', mission: 'Exercise the setup controls', first_goal: 'Verify the workspace',
    primary_model: 'audit-primary', background_model: 'audit-background', vision_model: 'audit-vision', fallback_model: 'audit-fallback', autonomy_enabled: false,
  });
});

test('phone output list stays clickable with Details open', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#outputs');
  const workspace = page.locator('.outputs');
  const details = workspace.getByRole('complementary', { name: 'Details' });
  const toggleDetails = workspace.getByRole('button', { name: 'Details', exact: true });
  await expect(toggleDetails).toHaveAttribute('aria-pressed', 'true');
  for (const name of ['Hardware panel', 'Speaker', 'Microphone']) {
    await workspace.getByRole('button', { name: new RegExp(`^${name} `) }).click({ timeout: 5000 });
    await expect(details.getByRole('heading', { name, exact: true })).toBeVisible();
  }
  const filter = workspace.getByRole('searchbox', { name: 'Filter outputs' });
  await filter.fill('no audit output');
  await expect(workspace.getByText('No output matches.')).toBeVisible();
  await filter.clear();
  await toggleDetails.click();
  await expect(details).toBeHidden();
  await toggleDetails.click();
  await expect(details.getByRole('heading', { name: 'Microphone', exact: true })).toBeVisible();
});

test('General settings save each field and restore the form after a conflict', async ({ page }) => {
  const app = (await (await page.request.get('/api/settings')).json()).app;
  let simulateConflict = true;
  await page.route('**/api/settings/patch', route => {
    if (!simulateConflict) return route.continue();
    return route.fulfill({ status: 409, json: { error: 'Settings changed during this audit.' } });
  });
  await page.addInitScript(() => {
    if ('Notification' in window) Object.defineProperty(Notification, 'permission', { get: () => 'denied' });
  });
  const form = page.locator('.settings-fields');
  const save = page.getByRole('button', { name: 'Save & apply' });
  const theme = form.getByLabel('Theme', { exact: true });
  const textSize = form.getByLabel('Text size', { exact: true });
  const flags = [
    ['Reduce interface motion', 'reduce_motion'], ['Enter sends a message', 'send_with_enter'],
    ['Show tool activity in chat', 'show_chat_activity'], ['Notify when a task finishes', 'notify_tasks'],
  ] as const;
  const changed = { ...app, theme: app.theme === 'dark' ? 'light' : 'dark', text_size: app.text_size === 'large' ? 'small' : 'large' };
  for (const [, key] of flags) changed[key] = !app[key];

  await page.goto('/#preferences');
  await expect(save).toBeDisabled();
  await theme.selectOption(changed.theme);
  await save.click();
  await expect(page.getByRole('alert').filter({ hasText: 'Settings changed during this audit.' })).toBeVisible();
  await page.getByRole('button', { name: 'Reload settings' }).click();
  await expect(theme).toHaveValue(app.theme);
  await expect(save).toBeDisabled();
  simulateConflict = false;

  const setFields = async (values: typeof app) => {
    await theme.selectOption(values.theme);
    await textSize.selectOption(values.text_size);
    for (const [label, key] of flags) await form.getByRole('switch', { name: label, exact: true }).setChecked(values[key]);
    await save.click();
    await expect(page.getByRole('status').filter({ hasText: 'Preferences saved.' })).toBeVisible();
  };
  await setFields(changed);
  await page.reload();
  await expect(theme).toHaveValue(changed.theme);
  await expect(textSize).toHaveValue(changed.text_size);
  await expect(page.locator('html')).toHaveAttribute('data-theme', changed.theme);
  for (const [label, key] of flags) {
    await expect(form.getByRole('switch', { name: label, exact: true })).toBeChecked({ checked: changed[key] });
  }
  await setFields(app);
});
