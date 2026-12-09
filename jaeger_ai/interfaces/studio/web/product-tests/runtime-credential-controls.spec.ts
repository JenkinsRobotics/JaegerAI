import { expect, inventoryControls, test } from './audit-fixture';

const numerics = [
  ['Sampling temperature', 'temperature', 0.35],
  ['Provider request timeout (seconds)', 'timeout_s', 58],
  ['GPU layers', 'gpu_layers', 0],
  ['Context tokens', 'ctx', 4096],
  ['Reply tokens', 'max_tokens', 320],
  ['Model rounds', 'max_iterations', 4],
  ['Tool calls', 'max_tool_calls', 5],
  ['Turn timeout (seconds)', 'turn_timeout_s', 90],
  ['Turn token budget', 'turn_token_budget', 1200],
] as const;

const switches = [
  ['Protect context window', 'context_protection'],
  ['Prune stale tool results', 'prune_stale_results'],
  ['Enable agentic tools', 'tools_enabled'],
  ['Read-only tool admission', 'read_only_tools'],
  ['Restore conversation context', 'persist_sessions'],
  ['Record turn history', 'record_history'],
] as const;

for (const width of [390, 565, 1440]) {
  test(`Agent runtime validates, saves and reloads execution limits at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const initial = await page.request.get('/api/settings').then(response => response.json());
    let settings = structuredClone(initial);
    const writes = [];
    let reject = true;
    await page.route('**/api/settings', request => request.fulfill({ json: settings }));
    await page.route('**/api/settings/patch', request => {
      const body = request.request().postDataJSON();
      writes.push(body);
      if (reject) return request.fulfill({ status: 409, json: { error: 'Fixture runtime configuration changed.' } });
      Object.assign(settings.agent, body.changes.agent);
      return request.fulfill({ json: { settings, restarted: false } });
    });
    await page.goto('/#runtime-settings');
    const panel = page.locator('.settings-page');
    const apply = panel.getByRole('button', { name: 'Save & apply' });
    const temperature = panel.getByRole('spinbutton', { name: 'Sampling temperature' });
    await expect(temperature).toBeEditable({ timeout: 5500 });
    const report = [{ route: 'runtime-settings', frame: '/', state: 'Runtime settings loaded', controls: await inventoryControls(panel) }];
    await expect(apply).toBeDisabled();
    await temperature.fill('3');
    await apply.click();
    expect(await temperature.evaluate(input => (input as HTMLInputElement).validity.rangeOverflow)).toBe(true);
    expect(writes).toHaveLength(0);
    const expected: Record<string, number | boolean> = {};
    for (const [label, key, value] of numerics) {
      const input = panel.getByRole('spinbutton', { name: label, exact: true });
      const chosen = initial.agent[key] === value ? value + 1 : value;
      await input.fill(String(chosen));
      expected[key] = chosen;
    }
    for (const [label, key] of switches) {
      const control = panel.getByRole('switch', { name: label, exact: true });
      await control.click();
      const enabled = !initial.agent[key];
      enabled ? await expect(control).toBeChecked() : await expect(control).not.toBeChecked();
      expected[key] = enabled;
    }
    report.push({ route: 'runtime-settings', frame: '/', state: 'Runtime settings ready to save', controls: await inventoryControls(panel) });
    await apply.click();
    const failure = panel.getByRole('alert');
    await expect(failure).toContainText('Fixture runtime configuration changed.');
    report.push({ route: 'runtime-settings', frame: '/', state: 'Runtime settings save rejected', controls: await inventoryControls(panel) });
    await expect(temperature).toHaveValue(String(expected.temperature));
    await failure.getByRole('button', { name: 'Reload settings' }).click();
    await expect(temperature).toHaveValue(String(initial.agent.temperature));
    expect(writes).toEqual([{ changes: { agent: expected }, expected: { agent: initial.agent } }]);
    reject = false;
    await temperature.fill(String(expected.temperature));
    await apply.click();
    await expect(panel.getByRole('status')).toContainText('Preferences saved.');
    expect(writes.at(-1)).toEqual({ changes: { agent: { temperature: expected.temperature } }, expected: { agent: initial.agent } });
    await page.reload();
    await expect(temperature).toHaveValue(String(expected.temperature));
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Credentials stores and removes only the selected fixture keys at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    let rows = [{ name: 'FIXTURE_EXISTING_KEY' }];
    let offline = true;
    const writes: unknown[] = [];
    const removals: string[] = [];
    await page.route('**/api/settings/credentials', request => offline
      ? request.fulfill({ status: 503, json: { error: 'Fixture credential list unavailable.' } })
      : request.fulfill({ json: rows }));
    await page.route('**/api/credentials', request => {
      const draft = request.request().postDataJSON();
      writes.push(draft);
      rows = [...rows.filter(row => row.name !== draft.name), { name: draft.name }];
      return request.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/settings/credentials/delete', request => {
      const { name } = request.request().postDataJSON();
      removals.push(name);
      rows = rows.filter(row => row.name !== name);
      return request.fulfill({ json: { ok: true } });
    });
    await page.goto('/#credentials');
    const panel = page.locator('.settings-page');
    const key = panel.getByRole('textbox', { name: 'Environment variable' });
    const secret = panel.getByLabel('Secret', { exact: true });
    const save = panel.getByRole('button', { name: 'Store credential' });
    const retry = panel.getByRole('button', { name: 'Reload credentials' });
    await expect(retry).toBeVisible({ timeout: 5500 });
    const report = [{ route: 'credentials', frame: '/', state: 'Credential list unavailable', controls: await inventoryControls(panel) }];
    await expect(save).toBeDisabled();
    await expect(panel.getByText('No credentials stored.', { exact: false })).toHaveCount(0);
    offline = false;
    await retry.click();
    const removeExisting = panel.getByRole('button', { name: 'Remove FIXTURE_EXISTING_KEY' });
    await expect(removeExisting).toBeVisible();
    await expect(secret).toHaveAttribute('type', 'password');
    await key.fill('INVALID KEY');
    await secret.fill('disposable-fixture-value');
    await save.click();
    expect(await key.evaluate(input => (input as HTMLInputElement).validity.patternMismatch)).toBe(true);
    expect(writes).toHaveLength(0);
    await key.fill('FIXTURE_NEW_KEY');
    report.push({ route: 'credentials', frame: '/', state: 'Fixture credential ready to store', controls: await inventoryControls(panel) });
    await save.click();
    await expect(panel.getByRole('status')).toContainText('Credential saved.');
    await expect(secret).toHaveValue('');
    const removeNew = panel.getByRole('button', { name: 'Remove FIXTURE_NEW_KEY' });
    await expect(removeNew).toBeVisible();
    report.push({ route: 'credentials', frame: '/', state: 'Stored fixture credentials', controls: await inventoryControls(panel) });
    expect(writes).toEqual([{ name: 'FIXTURE_NEW_KEY', value: 'disposable-fixture-value' }]);
    await key.fill('FIXTURE_DRAFT');
    await secret.fill('second-disposable-fixture-value');
    page.once('dialog', dialog => dialog.dismiss());
    await removeExisting.click();
    await expect(removeExisting).toBeVisible();
    expect(removals).toHaveLength(0);
    page.once('dialog', dialog => dialog.accept());
    await removeExisting.click();
    await expect(removeExisting).toHaveCount(0);
    await expect(removeNew).toBeVisible();
    await expect(secret).toHaveValue('second-disposable-fixture-value');
    page.once('dialog', dialog => dialog.accept());
    await removeNew.click();
    await expect(removeNew).toHaveCount(0);
    await expect(panel.getByText('No credentials stored.', { exact: false })).toBeVisible();
    expect(removals).toEqual(['FIXTURE_EXISTING_KEY', 'FIXTURE_NEW_KEY']);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
