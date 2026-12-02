import { expect, test } from '@playwright/test';

test('Pack demo puts a look on its own stage, lists the pack files and closes its player on leaving', async ({ page, request }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Avatar section' }).click();
  await page.getByRole('button', { name: 'Pack demo', exact: true }).click();
  await expect(page.locator('.demo-stage iframe')).toBeVisible({ timeout: 30000 });
  expect((await (await request.get('/players')).json()).length).toBe(1);
  await expect(page.getByRole('button', { name: 'Stop everything' })).toBeVisible();
  await page.getByRole('tab', { name: 'Assets' }).click();
  await page.getByRole('button', { name: 'avatar.yaml', exact: true }).click();
  await expect(page.locator('.demo-preview pre')).toContainText('avatar/v1');
  await page.getByRole('tab', { name: 'Looks' }).click();
  await expect(page.getByRole('button', { name: 'On stage' })).toBeVisible();
  await page.getByRole('button', { name: 'Avatar library', exact: true }).click();
  await expect.poll(async () => (await (await request.get('/players')).json()).length).toBe(0);
});
