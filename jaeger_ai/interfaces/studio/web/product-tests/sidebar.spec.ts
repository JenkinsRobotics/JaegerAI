import { expect, test } from '@playwright/test';

test('the header opens and closes chat history at a narrow viewport', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 724 });
  await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '0'));
  await page.goto('/#chat');

  const show = page.getByRole('button', { name: 'Show the left panel', exact: true });
  const hide = page.getByRole('button', { name: 'Hide the left panel', exact: true });
  const history = page.locator('.nx-fly #conversation-history');
  await expect(history).toBeHidden();
  await page.getByRole('button', { name: /^(Show the left panel|Dock the panel)$/ }).click();
  await expect(history).toBeVisible();
  await expect(hide).toHaveAttribute('aria-expanded', 'true');
  await hide.click();
  await expect(show).toHaveAttribute('aria-expanded', 'false');
  await expect(history).toBeHidden();
  await show.click();
  await page.keyboard.press('Escape');
  await expect(history).toBeHidden();

  await page.setViewportSize({ width: 1440, height: 980 });
  await page.getByRole('button', { name: 'Dock the panel', exact: true }).click();
  await expect(page.locator('.nx-dock #conversation-history')).toBeVisible();
  await page.getByRole('button', { name: 'Let the panel float', exact: true }).click();
  await expect(page.locator('.nx-dock')).toHaveCount(0);
});
