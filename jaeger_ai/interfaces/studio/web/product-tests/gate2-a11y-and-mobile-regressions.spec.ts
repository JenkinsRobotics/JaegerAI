import AxeBuilder from '@axe-core/playwright';
import { expect, test } from './audit-fixture';

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

for (const route of ['scheduled', 'droid', 'models'] as const) {
  test(`WCAG 2.2 AA [default] (#${route}) has zero serious or critical axe violations`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/#${route}`);
    await expect(page.locator('.nx-main')).toBeVisible({ timeout: 20000 });
    if (route === 'scheduled') {
      await expect(page.locator('a[href="#tasks"]')).toBeVisible({ timeout: 15000 });
    } else if (route === 'droid') {
      await expect(page.locator('a[href="#stream-deck"]')).toBeVisible({ timeout: 15000 });
    } else if (route === 'models') {
      await expect(page.locator('.jg-mh-mode-card').first()).toBeVisible({ timeout: 15000 });
    }
    await page.waitForTimeout(250);

    const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
    const seriousOrCritical = results.violations
      .filter(v => v.impact === 'critical' || v.impact === 'serious')
      .map(v => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.slice(0, 5).map(n => n.target.join(' ')),
      }));

    expect(seriousOrCritical, `Serious/critical a11y violations on #${route}`).toEqual([]);
  });
}

test('#models routing mode cards fit within 390px mobile viewport without horizontal clipping', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#models');
  const cards = page.locator('.jg-mh-mode-card');
  await expect(cards.first()).toBeVisible({ timeout: 20000 });

  const clipped = await cards.evaluateAll(nodes =>
    nodes
      .map(el => {
        const r = el.getBoundingClientRect();
        return { right: Math.round(r.right), width: Math.round(r.width), innerWidth: window.innerWidth };
      })
      .filter(m => m.right > m.innerWidth + 2),
  );
  expect(clipped, '#models .jg-mh-mode-card clipped past 390px mobile viewport').toEqual([]);
});

test('#ai-live boots with zero iframes and zero console/network errors when optional :8791 avatar app is offline', async ({ page }) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/#ai-live');
  await expect(page.locator('.nx-workspace')).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(800);

  await expect(page.locator('iframe')).toHaveCount(0);
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
