import { expect, inventoryControls, openSettings, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`System Health recovers from failed actions on ${route} at ${width}px`, async ({ page }, info) => {
    let auditOffline = true;
    let healthy = false;
    let restartOffline = true;
    const writes: unknown[] = [];
    await page.route(url => url.pathname.includes('/v1/system/'), request => {
      const endpoint = new URL(request.request().url()).pathname.split('/').at(-1);
      if (endpoint === 'health-audit') {
        if (auditOffline) return request.abort('connectionrefused');
        return request.fulfill({ json: { ok: true, healthy, issues: healthy ? [] : [{ severity: 'warning', summary: 'Fixture audit issue' }] } });
      }
      if (endpoint === 'self-heal') {
        writes.push(request.request().postDataJSON());
        healthy = true;
        return request.fulfill({ json: { ok: true, actions_taken: ['fixture repaired'] } });
      }
      if (endpoint === 'restart') {
        writes.push(request.request().postDataJSON());
        if (restartOffline) return request.abort('connectionrefused');
        return request.fulfill({ json: { ok: true, message: 'Fixture restart scheduled.' } });
      }
      return request.request().method() === 'GET' ? request.fallback() : request.abort();
    });
    await page.route(url => url.pathname.endsWith('/v1/diagnostics'), request => request.fulfill({
      json: { ok: true, sessions_count: 2, pending_approvals: 0, uptime_s: 120 },
    }));
    await page.route(url => url.pathname.endsWith('/v1/memory/facts'), request => request.fulfill({
      json: { ok: true, facts: [{ subject: 'Fixture', key: 'Test', value: 'Synthetic memory' }] },
    }));
    const panel = await openSettings(page, route, width, 'System Health');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [];
    const snapshot = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const status = (text: string | RegExp) => panel.getByRole('status').filter({ hasText: text });
    await expect(status(/could not audit gateway health/i)).toBeVisible({ timeout: 3500 });
    await expect(panel.getByText('Gateway health unavailable', { exact: true })).toBeVisible();
    await expect(panel.getByText(/runtime checks passed/)).toHaveCount(0);
    await snapshot('System Health audit unavailable');
    auditOffline = false;
    await panel.getByRole('button', { name: 'Re-Audit' }).click();
    await expect(panel.getByText('[warning] Fixture audit issue', { exact: true })).toBeVisible();
    await snapshot('System Health audit has issues');
    await panel.getByRole('button', { name: 'Self-Heal' }).click();
    await expect(status('fixture repaired')).toBeVisible();
    await expect(panel.getByText('Gateway Healthy', { exact: true })).toBeVisible();
    await panel.getByText('Full Health Audit JSON').click();
    await expect(panel.locator('pre').filter({ hasText: /"healthy": true/ })).toBeVisible();
    await panel.getByText('Gateway Diagnostics (/v1/diagnostics)', { exact: true }).click();
    await expect(status('Sessions: 2')).toBeVisible();
    await panel.getByText('Memory & Facts Summary (/v1/memory/facts)', { exact: true }).click();
    await expect(status('Synthetic memory')).toBeVisible();
    const restart = panel.getByRole('button', { name: 'Restart Gateway' });
    await restart.click();
    await expect(status('Could not request a Gateway restart.')).toBeVisible();
    await expect(restart).toBeEnabled();
    restartOffline = false;
    await restart.click();
    await expect(status('Fixture restart scheduled.')).toBeVisible();
    expect(writes).toEqual([{ restart_if_stale: false }, { reason: 'settings_ui_restart' }, { reason: 'settings_ui_restart' }]);
    await snapshot('System Health diagnostics open');
    const history = panel.getByRole('switch', { name: 'Computer history' });
    await history.click();
    await expect(history).toHaveAttribute('aria-checked', 'true');
    await panel.getByRole('button', { name: 'Pause', exact: true }).click();
    await panel.getByRole('button', { name: 'Resume', exact: true }).click();
    await panel.getByRole('button', { name: 'Choose', exact: true }).click();
    await expect(panel.getByRole('checkbox', { name: /Include foreground app names/ })).toBeDisabled();
    await panel.getByRole('button', { name: 'Search your history' }).click();
    await panel.getByRole('textbox', { name: 'Search activity' }).fill('does not match activity');
    await expect(panel.getByText('No matching activity.')).toBeVisible();
    await panel.getByRole('textbox', { name: 'Search activity' }).clear();
    await history.click();
    await expect(history).toHaveAttribute('aria-checked', 'false');
    const [deleteId, retainId] = await panel.evaluate(async () => {
      const opened = indexedDB.open('jaeger-private-services', 1);
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        opened.onsuccess = () => resolve(opened.result);
        opened.onerror = () => reject(opened.error);
      });
      const tx = db.transaction('activity', 'readwrite');
      const rows = tx.objectStore('activity');
      const first = rows.add({ at: Date.now() - 60000, label: 'Fixture deletion', source: 'Jaeger' });
      const second = rows.add({ at: Date.now(), label: 'Fixture deletion', source: 'Jaeger' });
      await new Promise<void>((resolve, reject) => {
        tx.oncomplete = () => resolve();
        tx.onabort = () => reject(tx.error);
      });
      db.close();
      window.dispatchEvent(new Event('jaeger-history-updated'));
      return [first.result, second.result];
    });
    const remove = panel.locator(`#jg-activity-delete-${deleteId}`);
    const retain = panel.locator(`#jg-activity-delete-${retainId}`);
    await expect(remove).toBeVisible();
    await expect(retain).toBeVisible();
    await snapshot('System Health history search and permissions open');
    const activityDay = remove.locator('xpath=ancestor::details[1]');
    const daySummary = activityDay.locator(':scope > summary');
    await daySummary.press('Enter');
    await expect(remove).toBeHidden();
    await daySummary.press('Space');
    await expect(remove).toBeVisible();
    page.once('dialog', dialog => dialog.dismiss());
    await remove.click();
    await expect(remove).toBeVisible();
    page.once('dialog', dialog => dialog.accept());
    await remove.click();
    await expect(remove).toHaveCount(0);
    await expect(retain).toBeVisible();
    const clear = panel.getByRole('button', { name: 'Clear history', exact: true });
    const otherEntries = await panel.getByRole('button', { name: 'Delete settings', exact: true }).all();
    for (const entry of otherEntries.reverse()) {
      const id = await entry.getAttribute('id');
      expect(id).toMatch(/^jg-activity-delete-\d+$/);
      const target = panel.locator(`#${id}`);
      page.once('dialog', dialog => dialog.accept());
      await target.click();
      await expect(target).toHaveCount(0);
    }
    page.once('dialog', dialog => dialog.dismiss());
    await retain.click();
    await expect(retain).toBeVisible();
    page.once('dialog', dialog => dialog.accept());
    await clear.click();
    await expect(clear).toBeDisabled();
    await expect(panel.getByText('No activity recorded.')).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Notifications save preferences and approve only the selected fixture email on ${route} at ${width}px`, async ({ page }, info) => {
    let configured = false;
    let rejectPreferences = true;
    const initial = { recipient: 'fixture@example.invalid', responses: false, tasks: false };
    let preferences = initial;
    let email: { message_id: string; channel: string; status: string; recipient: string; body: string } | undefined;
    const writes: Array<{ path: string; body: object }> = [];
    await page.route(url => url.pathname.includes('/v1/channels/'), request => {
      const path = new URL(request.request().url()).pathname.split('/v1/channels/')[1];
      if (path === 'status') return request.fulfill({ json: {
        ok: true, email_preferences: preferences, outbox: email ? [email] : [],
        channels: { configured_adapters: configured ? ['local_log', 'email', 'slack'] : ['local_log'] },
      } });
      const body = request.request().postDataJSON();
      writes.push({ path, body });
      if (path === 'email/preferences') {
        if (rejectPreferences) return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture preference conflict.' } });
        preferences = body;
      }
      else if (path === 'send') email = { ...body, message_id: 'fixture-email', status: 'queued_for_approval' };
      else if (path === 'messages/fixture-email/approve' && email) email.status = 'sent';
      else return request.abort();
      return request.fulfill({ json: { ok: true, message: email } });
    });
    const panel = await openSettings(page, route, width, 'Notifications & Channels');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [];
    const snapshot = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const queue = panel.getByRole('button', { name: 'Queue test email' });
    const refresh = panel.getByRole('button', { name: 'Refresh outbox' });
    const recipient = panel.getByRole('textbox', { name: 'Notification recipient' });
    await expect(recipient).toHaveValue(initial.recipient);
    await expect(queue).toBeDisabled();
    await snapshot('Notifications email transport unconfigured');
    configured = true;
    await recipient.fill('updated@example.invalid');
    await refresh.click();
    await expect(queue).toBeEnabled();
    await expect(recipient).toHaveValue('updated@example.invalid', { timeout: 3500 });
    await expect(panel.getByText('slack', { exact: true })).toBeVisible();
    await expect(panel.getByText('local_log', { exact: true })).toHaveCount(0);
    await snapshot('Notifications email transport configured');
    await panel.getByRole('checkbox', { name: /Responses · email/ }).check();
    await panel.getByRole('checkbox', { name: /Tasks · email/ }).check();
    const save = panel.getByRole('button', { name: 'Save email preferences' });
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Fixture preference conflict.' })).toBeVisible();
    expect(preferences).toEqual(initial);
    await expect(recipient).toHaveValue('updated@example.invalid');
    rejectPreferences = false;
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Email preferences saved.' })).toBeVisible();
    await expect.poll(() => preferences).toEqual({ recipient: 'updated@example.invalid', responses: true, tasks: true });
    await queue.click();
    const approve = panel.getByRole('button', { name: 'Approve and send' });
    await expect(approve).toBeVisible();
    await snapshot('Notifications test email awaiting approval');
    await approve.click();
    await expect(approve).toHaveCount(0);
    await expect(panel.getByText('updated@example.invalid · sent')).toBeVisible();
    expect(writes).toEqual([
      { path: 'email/preferences', body: preferences },
      { path: 'email/preferences', body: preferences },
      { path: 'send', body: { channel: 'email', recipient: 'updated@example.invalid', body: 'Test notification from Jaeger.' } },
      { path: 'messages/fixture-email/approve', body: {} },
    ]);
    await panel.getByRole('link', { name: 'Manage tasks' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'tasks');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
