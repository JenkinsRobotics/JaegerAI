import { expect, inventoryControls, nativeFeature, openSettings, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Revoke the isolated Gateway workspace grant from ${route} at ${width}px`, async ({ page, baseURL }) => {
    const endpoint = '/workspace-api/v1/authorized/grants';
    const grants = async () => {
      const response = await page.request.get(endpoint);
      expect(response.ok()).toBe(true);
      return (await response.json()).folder_grants as { root: string; operations: string[] }[];
    };
    const existing = (await grants()).filter(grant => /\/jaeger-ai-1\.0\.6-[a-z0-9_]{8}\/workspace$/.test(grant.root));
    expect(existing).toHaveLength(1);
    const [grant] = existing;
    const panel = await openSettings(page, route, width, 'Permissions & Safety');
    const revoke = panel.getByRole('button', { name: `Revoke folder grant for ${grant.root}`, exact: true });
    try {
      const response = page.waitForResponse(result => result.url().endsWith('/v1/authorized/grants') && result.request().method() === 'DELETE');
      await revoke.click();
      expect(await (await response).json()).toEqual({ ok: true, root: grant.root });
      await expect(revoke).toHaveCount(0);
      expect((await grants()).some(row => row.root === grant.root)).toBe(false);
    } finally {
      if (!(await grants()).some(row => row.root === grant.root)) {
        const restore = await page.request.post(endpoint, {
          data: grant, headers: { Origin: new URL(baseURL!).origin, 'X-Jaeger-Request': '1' },
        });
        expect(restore.ok()).toBe(true);
      }
      const restored = (await grants()).find(row => row.root === grant.root);
      expect(restored?.operations.toSorted()).toEqual(grant.operations.toSorted());
    }
  });
}

const policies = [
  { id: 'ask_on_write', label: 'Ask for approval' },
  { id: 'workspace_sandbox', label: 'Approve for me' },
  { id: 'full_access', label: 'Full access' },
];

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Settings permissions and governor use confirmed Gateway state on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let policy = 'workspace_sandbox';
    let agent = 'build';
    const existing = { root: '/fixture/retain-grant', operations: ['find_metadata'] };
    let grants: { root: string; operations: string[] }[] = [existing];
    let wrongRevokeReceipt = true;
    const settings = { direct_chat: false, owner_autonomy: false };
    const resources = { estop_active: false, idle_life_enabled: true, idle_life_status: 'ready' };
    const config = { enabled: true, cooldown_s: 300, max_actions_per_hour: 6, active_start_hour: 8, active_end_hour: 22 };
    const writes: { path: string; body: Record<string, unknown> }[] = [];
    let failPolicy = true;
    let badLatchResponse = true;
    let holdSchedule = false;
    let releaseSchedule!: () => void;
    const scheduleGate = new Promise<void>(resolve => { releaseSchedule = resolve; });
    await page.route(/\/v1\/(?:execution-mode|system\/(?:mode|resources|estop|idle-life)|authorized\/(?:grants|settings)|cognition\/(?:state|autonomy))$/, async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname.split('/v1/').at(-1)!;
      const method = req.method();
      const body = req.postDataJSON();
      if (method !== 'GET') writes.push({ path, body });
      if (path === 'execution-mode') {
        if (method === 'PUT' && failPolicy) {
          failPolicy = false;
          return route.abort('connectionrefused');
        }
        if (method === 'PUT') policy = body.autonomy_mode;
        return route.fulfill({ json: { ok: true, autonomy_mode: policy, modes: policies } });
      }
      if (path === 'system/mode') {
        if (method === 'POST') agent = body.mode;
        return route.fulfill({ json: { ok: true, mode: agent } });
      }
      if (path === 'authorized/settings') {
        Object.assign(settings, body);
        return route.fulfill({ json: { ok: true, settings } });
      }
      if (path === 'authorized/grants') {
        if (method === 'POST') {
          grants.push(body);
          return route.fulfill({ json: { ok: true, grant: body } });
        }
        if (method === 'DELETE') {
          if (wrongRevokeReceipt) {
            wrongRevokeReceipt = false;
            return route.fulfill({ json: { ok: true, root: existing.root } });
          }
          grants = grants.filter(grant => grant.root !== body.root);
          return route.fulfill({ json: { ok: true, root: body.root } });
        }
        return route.fulfill({ json: { ok: true, settings, folder_grants: grants } });
      }
      if (path === 'system/estop') {
        if (badLatchResponse) {
          badLatchResponse = false;
          return route.fulfill({ json: { ok: true } });
        }
        resources.estop_active = body.active;
      }
      if (path === 'system/idle-life') resources.idle_life_enabled = body.enabled;
      if (path === 'cognition/state' || path === 'cognition/autonomy') {
        if (path === 'cognition/state' && holdSchedule) await scheduleGate;
        if (method === 'POST' && !body.trigger_now) Object.assign(config, body);
        return route.fulfill({ json: { ok: true, autonomy: { config }, triggered: body?.trigger_now ? {} : undefined } });
      }
      return route.fulfill({ json: { ok: true, resources } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const nav = frame.getByRole('navigation', { name: 'Settings categories' });
    const menu = nav.locator('.jg-category-toggle');
    await expect(nav).toBeVisible();
    const visit = async (name: string) => {
      if (await menu.isVisible() && await menu.getAttribute('aria-expanded') !== 'true') await menu.click();
      await nav.getByRole('button', { name, exact: true }).click({ timeout: 5000 });
      const target = frame.getByRole('region', { name, exact: true });
      await expect(target).toBeVisible();
      return target;
    };
    const report = [];
    const permissions = await visit('Permissions & Safety');
    const framePath = await permissions.evaluate(() => location.pathname + location.search);
    const button = (name: string) => permissions.getByRole('button', { name, exact: true });
    await expect(button('Approve for me')).toHaveAttribute('aria-pressed', 'true', { timeout: 6000 });
    report.push({ route, frame: framePath, state: 'category: Permissions & Safety', controls: await inventoryControls(permissions) });
    await button('Ask for approval').click();
    await expect(permissions.getByRole('status')).toContainText('Could not reach the Gateway');
    await expect(button('Approve for me')).toHaveAttribute('aria-pressed', 'true');
    for (const { label } of [policies[0], policies[2], policies[1]]) {
      await button(label).click();
      await expect(button(label)).toHaveAttribute('aria-pressed', 'true');
    }
    await button('Plan (Read-Only)').click();
    await expect(button('Plan (Read-Only)')).toHaveAttribute('aria-pressed', 'true');
    await button('Build').click();
    await expect(button('Build')).toHaveAttribute('aria-pressed', 'true');
    for (const name of ['Direct Chat', 'Owner Autonomy']) {
      const control = permissions.getByRole('switch', { name, exact: true });
      await control.click();
      await expect(control).toHaveAttribute('aria-checked', 'true');
      await control.click();
      await expect(control).toHaveAttribute('aria-checked', 'false');
    }
    const root = '/fixture/audit-folder';
    await permissions.getByLabel('Folder path to grant').fill(root);
    await button('Grant Folder').click();
    const revoke = button(`Revoke folder grant for ${root}`);
    await expect(revoke).toBeVisible();
    report.push({ route, frame: framePath, state: 'form: Authorized folder grant', controls: await inventoryControls(permissions) });
    await revoke.click();
    await expect(permissions.getByRole('status')).toHaveText('Gateway did not confirm revocation of this folder grant.', { timeout: 2500 });
    await expect(revoke).toBeVisible();
    await expect(button(`Revoke folder grant for ${existing.root}`)).toBeVisible();
    await revoke.click();
    await expect(revoke).toBeHidden();
    await expect(button(`Revoke folder grant for ${existing.root}`)).toBeVisible();
    await button(`Revoke folder grant for ${existing.root}`).click();
    await expect(button(`Revoke folder grant for ${existing.root}`)).toBeHidden();
    expect(grants).toEqual([]);

    await button('Trigger E-Stop').click();
    await expect(frame.getByRole('alert')).toContainText('Gateway could not confirm Emergency Stop state');
    await expect(button('Trigger E-Stop')).toBeEnabled();
    await button('Trigger E-Stop').click();
    await expect(button('Release E-Stop')).toBeVisible();
    const general = await visit('General');
    await expect(general.getByRole('button', { name: 'Release Emergency Stop' })).toBeVisible();
    await general.getByRole('button', { name: 'Release Emergency Stop' }).click();
    await expect(general.getByRole('button', { name: 'Trigger Emergency Stop' })).toBeVisible();
    await visit('Permissions & Safety');
    await expect(button('Trigger E-Stop')).toBeVisible();

    holdSchedule = true;
    const governor = await visit('Autonomy & Governor');
    const cooldown = governor.getByLabel('Cooldown between actions (seconds)');
    const save = governor.getByRole('button', { name: 'Save Autonomy Schedule' });
    try {
      await expect(cooldown).toBeDisabled();
      await expect(save).toBeDisabled();
    } finally {
      releaseSchedule();
    }
    await expect(cooldown).toBeEnabled();
    await expect(cooldown).toHaveValue('300');
    await cooldown.fill('29');
    await expect(save).toBeDisabled();
    await cooldown.fill('450');
    await governor.getByRole('button', { name: 'Run Manual Tick Now' }).click();
    await expect(governor.getByRole('status')).toContainText('Ran manual proactive initiative tick.');
    expect(writes.at(-1)).toEqual({ path: 'cognition/autonomy', body: { trigger_now: true } });
    expect(config.cooldown_s).toBe(300);
    await expect(cooldown).toHaveValue('450');
    await governor.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(cooldown).toHaveValue('450');
    await governor.getByLabel('Max autonomous actions per hour').fill('8');
    await governor.getByLabel('Active start hour').clear();
    await expect(save).toBeDisabled();
    await governor.getByLabel('Active start hour').fill('9');
    await governor.getByLabel('Active end hour').fill('21');
    await governor.getByRole('switch', { name: 'Proactive autonomy' }).click();
    report.push({ route, frame: framePath, state: 'category: Autonomy & Governor', controls: await inventoryControls(governor) });
    await save.click();
    await expect(governor.getByRole('status')).toContainText('Saved proactive autonomy schedule.');
    expect(config).toMatchObject({ enabled: false, cooldown_s: 450, max_actions_per_hour: 8, active_start_hour: 9, active_end_hour: 21 });
    const idle = governor.getByRole('switch', { name: 'Idle Life' });
    await idle.click();
    await expect(idle).toHaveAttribute('aria-checked', 'false');
    await governor.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(cooldown).toHaveValue('450');
    expect(writes).toContainEqual({ path: 'authorized/grants', body: { root, operations: ['find_metadata', 'read'] } });
    expect(writes).toContainEqual({ path: 'authorized/grants', body: { root } });
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
