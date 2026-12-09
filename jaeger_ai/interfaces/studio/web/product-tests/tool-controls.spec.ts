import { expect, selectAuditedOption, test } from './audit-fixture';

for (const route of ['tools', 'config-tools']) for (const width of [390, 565, 1440]) {
  test(`tool permission switches, policy gates and filters work on ${route} at ${width}px`, async ({ page }, info) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const registry = page.getByRole('region', { name: /^Registered tools/ });
    const toggles = registry.getByRole('checkbox', { name: /^Enable / });
    const agentic = page.getByRole('checkbox', { name: 'Agentic tools enabled' });
    const readOnly = page.getByRole('checkbox', { name: 'Read-only tool admission' });
    await expect(toggles.first()).toBeVisible();
    const baseline = [await agentic.isChecked(), await readOnly.isChecked()];
    await agentic.setChecked(true);
    await readOnly.setChecked(false);

    const results: { name: string | null; before: boolean; changed: boolean; restored: boolean }[] = [];
    try {
      for (const toggle of await toggles.all()) {
        const name = await toggle.evaluate((input: HTMLInputElement) => input.labels?.[0]?.textContent?.trim() ?? null);
        const before = await toggle.isChecked();
        const result = { name, before, changed: false, restored: false };
        results.push(result);
        await toggle.setChecked(!before);
        result.changed = await toggle.isChecked() !== before;
        await toggle.setChecked(before);
        result.restored = await toggle.isChecked() === before;
        expect(result, name ?? 'Tool switch').toMatchObject({ changed: true, restored: true });
      }
    } finally {
      await info.attach('tool-switch-results', { body: JSON.stringify({ route, width, results }), contentType: 'application/json' });
    }

    const search = page.getByRole('searchbox', { name: 'Search tools' });
    const access = page.getByRole('combobox', { name: 'Access', exact: true });
    const status = page.getByRole('combobox', { name: 'State', exact: true });
    const clear = registry.getByRole('button', { name: 'Clear filters', exact: true });
    await search.fill('no-tool-matches-this-ui-audit-string');
    await expect(registry.getByText('No tools match these filters.')).toBeVisible();
    await selectAuditedOption(access, 'hardware');
    await selectAuditedOption(status, 'Unavailable');
    await clear.click();
    await expect(search).toHaveValue('');
    await expect(access).toHaveValue('all');
    await expect(status).toHaveValue('all');
    await expect(toggles).toHaveCount(results.length);

    await selectAuditedOption(access, 'write');
    await expect(toggles.first()).toBeVisible();
    await readOnly.setChecked(true);
    for (const toggle of await toggles.all()) await expect(toggle).toBeDisabled();
    await selectAuditedOption(access, 'read');
    const readTool = toggles.first();
    await expect(readTool).toBeEnabled();
    await agentic.setChecked(false);
    await expect(readTool).toBeDisabled();
    await agentic.setChecked(baseline[0]);
    await readOnly.setChecked(baseline[1]);
  });

  test(`a tool preference saves and reloads through the isolated Operator on ${route} at ${width}px`, async ({ page }) => {
    const settings = () => page.request.get('/api/settings').then(response => response.json());
    const initial = (await settings()).agent;
    const name = 'read_file';
    expect(initial.tools_enabled).toBe(true);
    expect(initial.disabled_tools).not.toContain(name);
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const toggle = page.getByRole('checkbox', { name: `Enable ${name}`, exact: true });
    const save = page.getByRole('button', { name: 'Save & apply', exact: true });
    const status = page.getByRole('combobox', { name: 'State', exact: true });
    const search = page.getByRole('searchbox', { name: 'Search tools' });
    await search.fill(name);
    await expect(toggle).toBeChecked();
    await toggle.uncheck();
    await selectAuditedOption(status, 'Disabled');
    await expect(toggle).toBeVisible();
    expect((await settings()).agent.disabled_tools).toEqual(initial.disabled_tools);
    const applied = page.waitForResponse(response => response.url().endsWith('/api/settings') && response.request().method() === 'POST');
    await save.click();
    expect((await applied).ok()).toBe(true);
    await expect.poll(async () => (await settings()).agent.disabled_tools).toEqual([...initial.disabled_tools, name]);
    await page.reload();
    await search.fill(name);
    await expect(toggle).not.toBeChecked();
    await selectAuditedOption(status, 'Enabled');
    await expect(toggle).toHaveCount(0);
    await selectAuditedOption(status, 'all');
    await toggle.check();
    await save.click();
    await expect.poll(async () => (await settings()).agent.disabled_tools).toEqual(initial.disabled_tools);
  });
}
