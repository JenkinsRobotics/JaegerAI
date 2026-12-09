import { expect, test } from './audit-fixture';
import { SETTINGS_ITEMS } from '../src/settings/catalog';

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

for (const width of [390, 565, 1440]) {
  test(`settings navigation filters and opens a result from the shell at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('nx-shell-jaeger-agent-dock', '0');
    });
    await page.goto('/#settings');
    const panel = page.getByLabel('Section pages');
    const search = panel.getByRole('searchbox', { name: 'Search settings navigation' });
    const models = panel.getByRole('button', { name: 'Models', exact: true });
    const general = panel.getByRole('button', { name: 'General', exact: true });
    const show = page.getByRole('button', { name: width < 760 ? 'Show the left panel' : 'Dock the panel', exact: true });
    await show.click();
    await expect(search).toBeVisible();
    await expect(models).toBeVisible();
    await expect(general).toBeVisible();
    await search.fill('no matching settings navigation row');
    await expect(panel.getByRole('button')).toHaveCount(0);
    await search.clear();
    await expect(general).toBeVisible();
    await search.fill('Models');
    await expect(models).toBeVisible();
    await expect(general).toBeHidden();
    await models.click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'models');
    if (width < 760) {
      await expect(panel).toBeHidden();
      await show.click();
    }
    await expect(search).toHaveValue('Models');
    await search.clear();
    await expect(general).toBeVisible();
  });

  test(`every Settings index link opens its page at ${width}px`, async ({ page }, info) => {
    const route = 'settings-home';
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const search = page.getByRole('searchbox', { name: 'Search all settings' });
    const links = page.locator('.settings-links a');
    await expect(links).toHaveCount(SETTINGS_ITEMS.length);
    await search.fill('no matching settings index row');
    await expect(page.getByText('No matching settings.')).toBeVisible();
    await expect(links).toHaveCount(0);
    await search.clear();
    await expect(links).toHaveCount(SETTINGS_ITEMS.length);
    const active = page.locator('[data-studio-route]');
    const results: { label: string; expected: string; observed: string | null }[] = [];
    try {
      for (const item of SETTINGS_ITEMS) {
        const link = links.filter({ hasText: item.hint });
        await expect(link).toHaveAttribute('href', `#${item.id}`);
        const label = (await link.innerText()).trim().replace(/\s+/g, ' ');
        const result = { label, expected: item.id, observed: null as string | null };
        results.push(result);
        await link.click();
        await expect(active).toHaveAttribute('data-studio-route', item.id);
        result.observed = await active.getAttribute('data-studio-route');
        await page.goBack();
        await expect(active).toHaveAttribute('data-studio-route', route);
      }
    } finally {
      await info.attach('settings-link-results', { body: JSON.stringify({ route, width, results }), contentType: 'application/json' });
    }
  });
}
