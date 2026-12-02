import { expect, test } from '@playwright/test';

test('Outputs lists displays and sound; a display can be made, renamed, kept and removed; views switch', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Robot section' }).click();
  await page.getByRole('button', { name: 'Outputs', exact: true }).click();
  const rows = page.locator('.output-list tbody tr');
  await expect(rows.filter({ hasText: 'Speaker' })).toBeVisible();
  await expect(rows.filter({ hasText: 'Microphone' })).toBeVisible();
  await page.getByRole('button', { name: 'New display' }).click();
  const details = page.getByRole('complementary', { name: 'Details' });
  await details.getByLabel('Name').fill('Desk');
  await page.reload();
  await expect(rows.filter({ hasText: 'Desk' })).toContainText('Virtual display');
  await page.getByRole('group', { name: 'Kind of output' }).getByRole('button', { name: 'Sound' }).click();
  await expect(rows).toHaveCount(2);
  await rows.filter({ hasText: 'Speaker' }).click();
  await expect(details.getByLabel('Device')).toBeVisible();
  await page.getByRole('group', { name: 'Kind of output' }).getByRole('button', { name: 'All' }).click();
  await page.getByRole('button', { name: 'View', exact: true }).click();
  await page.getByRole('menuitemradio', { name: 'Grid view' }).click();
  await page.locator('.output-grid .pack-card', { hasText: 'Desk' }).click();
  await details.getByRole('button', { name: 'Remove display' }).click();
  await expect(page.locator('.output-grid .pack-card', { hasText: 'Desk' })).toHaveCount(0);
});

test('the speaker switch sends the reply preference and shows the saved response', async ({ page, request }) => {
  // Exercise the UI contract without starting a real voice/model engine in the
  // shared browser fixture. Persistence and hot updates have backend coverage.
  let settings = await (await request.get('/api/settings')).json();
  settings.voice = { ...settings.voice, enabled: true, speak_replies: true };
  await page.route('**/api/settings', route => route.fulfill({ json: settings }));
  let patch: unknown;
  await page.route('**/api/chat/settings', async route => {
    patch = route.request().postDataJSON();
    settings = { ...settings, voice: { ...settings.voice, ...(patch as {voice: object}).voice } };
    await route.fulfill({ json: { settings, restarted: false } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Robot section' }).click();
  await page.getByRole('button', { name: 'Outputs', exact: true }).click();
  const speaker = page.getByRole('switch', { name: 'Speaker on' });
  await expect(speaker).toBeChecked();
  await speaker.click();
  await expect(speaker).not.toBeChecked();
  expect(patch).toEqual({ voice: { speak_replies: false } });
  await speaker.click();
  await expect(speaker).toBeChecked();
  expect(patch).toEqual({ voice: { speak_replies: true } });
});

test('display window failures are shown and New display reveals hidden details', async ({page}) => {
  await page.addInitScript(() => {
    localStorage.setItem('outputs-details', '0');
    (window as unknown as {pywebview: unknown}).pywebview = {api: {
      open_display: async () => {throw new Error('Display could not open');},
      open_displays: async () => [],
      startup_displays: async () => [],
    }};
  });
  await page.goto('/#outputs');
  await page.getByRole('button', {name:'New display',exact:true}).click();
  const details=page.getByRole('complementary',{name:'Details'});
  await expect(details.getByLabel('Name')).toBeVisible();
  await details.getByRole('switch',{name:'Open in a window',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Display could not open');
  await expect(details.getByRole('switch',{name:'Open in a window',exact:true})).not.toBeChecked();
});
