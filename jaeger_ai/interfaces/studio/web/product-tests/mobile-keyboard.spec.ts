import { expect, test } from './audit-fixture';

test.use({ viewport: { width: 380, height: 840 }, isMobile: true, hasTouch: true });

test('a panned phone viewport keeps the active composer and Stop above the keyboard', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
    // iOS can both shrink and pan the visual viewport while leaving the layout viewport intact.
    const viewport = Object.assign(new EventTarget(), { height: 840, width: 380, offsetTop: 0, offsetLeft: 0, scale: 1 });
    Object.defineProperty(window, 'visualViewport', { value: viewport });
  });
  await page.goto('/#chat');
  await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
  await page.getByRole('button', { name: 'Jaeger (Main)', exact: true }).click();
  const nav = page.locator('.nx-app > .nx-tray');
  const input = page.getByRole('combobox', { name: 'Message the agent' });
  await expect(nav).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();
  await input.fill('UI audit: hold this turn for queue controls.');
  await input.press('Enter');
  const stop = page.getByRole('button', { name: 'Stop agent', exact: true });
  await expect(stop).toBeVisible();
  await input.fill('Keep this follow-up draft');

  await page.evaluate(() => {
    const viewport = window.visualViewport!;
    Object.assign(viewport, { height: 372, offsetTop: 400 });
    viewport.dispatchEvent(new Event('resize'));
    viewport.dispatchEvent(new Event('scroll'));
  });
  await expect(nav).toBeHidden({ timeout: 3000 });
  await expect(input).toBeFocused();
  for (const control of [input, stop]) {
    expect(await control.evaluate(element => {
      const rect = element.getBoundingClientRect();
      const { offsetTop, height } = window.visualViewport!;
      const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return rect.top >= offsetTop && rect.bottom <= offsetTop + height && element.contains(hit);
    })).toBe(true);
  }
  const stopped = page.waitForResponse(response => response.url().endsWith('/api/stop') && response.request().method() === 'POST');
  await stop.tap();
  expect((await stopped).ok()).toBe(true);
  await expect(page.getByRole('status').filter({ hasText: /^Ready$/ })).toBeVisible();

  await page.evaluate(() => {
    const viewport = window.visualViewport!;
    Object.assign(viewport, { height: 840, offsetTop: 0 });
    viewport.dispatchEvent(new Event('resize'));
  });
  await expect(nav).toBeVisible();
  await expect(input).toHaveValue('Keep this follow-up draft');
});
