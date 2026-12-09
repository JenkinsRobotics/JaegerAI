import { expect, inventoryControls, test } from './audit-fixture';
import type { Settings } from '../src/types';

for (const width of [390, 565, 1440]) {
  test(`Instructions save only confirmed changes while preserving another window's settings at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    settings.agent = { ...settings.agent, system_prompt: 'Fixture standing instructions', persist_sessions: false };
    const changes = { system_prompt: 'First fixture line\nSecond fixture line', persist_sessions: true };
    const expected = { system_prompt: settings.agent.system_prompt, persist_sessions: settings.agent.persist_sessions };
    const attempts: unknown[] = [];
    const fullWrites: unknown[] = [];
    await page.route('**/api/settings', request => {
      if (request.request().method() === 'GET') return request.fulfill({ json: settings });
      fullWrites.push(request.request().postDataJSON());
      return request.fulfill({ status: 409, json: { error: 'Fixture refused a full settings write.' } });
    });
    await page.route('**/api/settings/patch', request => {
      attempts.push(request.request().postDataJSON());
      if (attempts.length === 1) return request.fulfill({ status: 409, json: { error: 'Fixture settings conflict.' } });
      if (attempts.length === 2) return request.fulfill({ json: { settings, restarted: false } });
      settings.agent = { ...settings.agent, ...request.request().postDataJSON().changes.agent };
      return request.fulfill({ json: { settings, restarted: true } });
    });

    await page.goto('/#instructions');
    const panel = page.locator('.settings-page');
    const text = panel.getByRole('textbox', { name: 'Standing instructions', exact: true });
    const persist = panel.getByRole('checkbox', { name: 'Restore conversation context after restart', exact: true });
    const save = panel.getByRole('button', { name: 'Save & apply', exact: true });
    await expect(text).toHaveValue(expected.system_prompt);
    const report = [{ route: 'instructions', frame: '/', state: 'Instructions settings loaded', controls: await inventoryControls(panel) }];
    await text.fill(changes.system_prompt);
    await persist.check();
    settings.agent = { ...settings.agent, model: 'model-set-in-another-window' };
    await save.click();
    await expect(panel.getByRole('alert')).toContainText('Fixture settings conflict.');
    await expect(text).toHaveValue(changes.system_prompt);
    await expect(persist).toBeChecked();

    await save.click();
    await expect(panel.getByRole('alert')).toContainText('Gateway did not confirm the instructions settings.');
    await expect(text).toHaveValue(changes.system_prompt);
    await expect(persist).toBeChecked();
    await save.click();
    await expect(panel.getByRole('status')).toContainText('Instructions saved');
    await expect(save).toBeDisabled();
    expect(attempts).toEqual(Array.from({ length: 3 }, () => ({ changes: { agent: changes }, expected: { agent: expected } })));
    expect(fullWrites).toEqual([]);
    expect(settings.agent.model).toBe('model-set-in-another-window');
    await page.reload();
    await expect(text).toHaveValue(changes.system_prompt);
    await expect(persist).toBeChecked();
    await expect(save).toBeDisabled();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
