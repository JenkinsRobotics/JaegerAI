import { expect, inventoryControls, test } from './audit-fixture';

const links = [
  ['Choose enabled tools and read-only access →', 'config-tools'],
  ['Manage connections and grants →', 'config-integrations'],
  ['Autonomy and limits →', 'config-cadence'],
  ['Helper limits →', 'helpers'],
  ['Credentials →', 'credentials'],
  ['Data controls →', 'data-settings'],
] as const;

for (const width of [390, 565, 1440]) {
  test(`Permissions verify rule revocation and open each destination at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const first = { rule_id: 'fixture-a', label: 'Fixture read tool', pattern: 'notes/a.txt' };
    const second = { rule_id: 'fixture-b', label: 'Fixture read tool', pattern: 'notes/b.txt' };
    let rules = [first, second];
    const deletes: string[] = [];
    await page.route('**/api/permissions', route => route.fulfill({ json: {
      host_mode: 'Fixture host policy', tools_enabled: true, read_only: true, pending: [],
    } }));
    await page.route('**/v1/permissions/rules', route => route.fulfill({ json: { ok: true, rules, count: rules.length } }));
    await page.route('**/v1/permissions/rules/*', route => {
      expect(route.request().method()).toBe('DELETE');
      const rule_id = new URL(route.request().url()).pathname.split('/').at(-1)!;
      deletes.push(rule_id);
      if (deletes.length === 1) return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture owner verification failed.' } });
      if (deletes.length === 2) return route.fulfill({ json: { ok: true, rule_id: second.rule_id } });
      rules = rules.filter(rule => rule.rule_id !== rule_id);
      return route.fulfill({ json: { ok: true, rule_id } });
    });
    await page.goto('/#permissions');
    const panel = page.locator('.settings-page');
    const revoke = (rule: typeof first) => panel.getByRole('button', { name: `Revoke ${rule.label}: ${rule.pattern}`, exact: true });
    await expect(revoke(first)).toHaveCount(1, { timeout: 3500 });
    await expect(revoke(second)).toHaveCount(1);
    await expect(panel.getByText('Agent tools: Read only', { exact: true })).toBeVisible();
    const report = [{ route: 'permissions', frame: '/', state: 'page: Saved Gateway permissions', controls: await inventoryControls(panel) }];
    await revoke(first).click();
    const alert = panel.getByRole('alert');
    await expect(alert).toContainText('Fixture owner verification failed.');
    await expect(revoke(first)).toBeVisible();
    await revoke(first).click();
    await expect(alert).toContainText('Gateway did not confirm that the rule was revoked.');
    await expect(revoke(first)).toBeVisible();
    await revoke(first).click();
    await expect(revoke(first)).toBeHidden();
    await expect(revoke(second)).toBeVisible();
    await revoke(second).click();
    await expect(panel.getByText('No saved rules.')).toBeVisible();
    expect(deletes).toEqual(['fixture-a', 'fixture-a', 'fixture-a', 'fixture-b']);
    for (const [label, destination] of links) {
      await panel.getByRole('link', { name: label, exact: true }).click();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', destination);
      await page.goBack();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'permissions');
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
