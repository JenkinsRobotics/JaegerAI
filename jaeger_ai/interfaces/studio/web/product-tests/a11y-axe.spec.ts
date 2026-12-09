import AxeBuilder from '@axe-core/playwright';
import { expect, test } from './audit-fixture';

const VIEWPORTS = [
  { name: 'mobile-iphone-pro', width: 402, height: 874 },
  { name: 'foldable-duo-book', width: 760, height: 840 },
  { name: 'tablet-ipad-mini', width: 744, height: 1133 },
  { name: 'desktop-macbook-14', width: 1512, height: 982 },
] as const;

const ROUTES = ['chat', 'board', 'settings-home'] as const;
const THEMES = ['dark', 'light'] as const;
const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

test.afterAll(async ({ request }) => {
  await request.post('/api/settings/patch', {
    data: { changes: { app: { theme: 'system' } } },
    headers: { 'X-Jaeger-Request': '1' },
  }).catch(() => undefined);
});

for (const theme of THEMES) {
  for (const vp of VIEWPORTS) {
    for (const route of ROUTES) {
      test(`WCAG 2.2 AA [${theme}] [${vp.name}] (#${route}) has zero serious or critical axe violations`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: theme });
        await page.addInitScript(selectedTheme => {
          localStorage.setItem('jaeger.onboarding.dismissed', '1');
          localStorage.setItem('jaeger.theme', selectedTheme);
        }, theme);
        await page.request.post('/api/settings/patch', {
          data: { changes: { app: { theme } } },
          headers: { 'X-Jaeger-Request': '1' },
        }).catch(() => undefined);

        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(`/#${route}`);
        await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route, { timeout: 20000 });
        await expect(page.locator('.nx-main')).toBeVisible({ timeout: 20000 });
        await page.waitForTimeout(200);

        const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
        const seriousOrCritical = results.violations
          .filter(v => v.impact === 'critical' || v.impact === 'serious')
          .map(v => ({
            id: v.id,
            impact: v.impact,
            help: v.help,
            nodes: v.nodes.slice(0, 5).map(n => n.target.join(' ')),
          }));

        expect(seriousOrCritical, `Serious/critical a11y violations on #${route} (${theme}, ${vp.name})`).toEqual([]);
      });
    }
  }
}
