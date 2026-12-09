import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

type Role = {
  role_id: string; title: string; mission: string; office_zone: string; default_model: string; character_id: string;
  allowed_tools: string[]; requires_owner_approval_for: string[]; enabled: boolean;
};

for (const width of [390, 565, 1440]) {
  test(`Office team editor saves the exact model and tools, and handles rejected roster changes at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const roles: Role[] = [{
      role_id: 'existing', title: 'Existing fixture member', mission: 'Retain this role until confirmed.',
      office_zone: 'engineering', default_model: '', character_id: '', allowed_tools: ['read_file'],
      requires_owner_approval_for: [], enabled: true,
    }];
    const writes: Record<string, unknown>[] = [];
    const removed: string[] = [];
    const unexpected: string[] = [];
    let deniedOffDuty = true;
    let deniedHire = true;
    let releaseToggle!: () => void;
    let releaseHire!: () => void;
    const toggling = new Promise<void>(resolve => { releaseToggle = resolve; });
    const hiring = new Promise<void>(resolve => { releaseHire = resolve; });
    let modelRequests = 0;
    const persona = { character_id: 'fixture-persona', name: 'Fixture Persona', mode: 'companion' };
    await page.route(url => url.pathname.endsWith('/v1/models'), request => {
      modelRequests++;
      return request.fulfill({ json: { models: [{ id: 'fixture-model', name: 'Fixture model' }] } });
    });
    await page.route(url => url.pathname.endsWith('/v1/characters'), request => request.fulfill({
      json: { ok: true, identity: { ai_name: 'Fixture Agent' }, characters: [persona], office_team: roles },
    }));
    await page.route(url => /\/v1\/agents(?:\/existing|\/fixture-analyst)?$/.test(url.pathname), async request => {
      const method = request.request().method();
      const path = new URL(request.request().url()).pathname.split('/v1/agents')[1];
      if (method === 'GET' && !path) return request.fulfill({ json: { ok: true, office_team: roles, agents: [] } });
      if (method === 'POST' && !path) {
        const body = request.request().postDataJSON();
        writes.push(body);
        if (body.role_id === 'existing' && body.enabled === false && deniedOffDuty) {
          deniedOffDuty = false;
          await toggling;
          return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture off-duty change denied' } });
        }
        if (!body.role_id && deniedHire) {
          deniedHire = false;
          await hiring;
          return request.fulfill({ status: 400, json: { ok: false, error: 'Fixture hire rejected' } });
        }
        const role = { ...body, role_id: body.role_id || 'fixture-analyst' };
        for (const key of ['allowed_tools', 'requires_owner_approval_for']) {
          if (typeof role[key] === 'string') role[key] = role[key].split(',').map((value: string) => value.trim()).filter(Boolean);
        }
        const existing = roles.findIndex(item => item.role_id === role.role_id);
        if (existing < 0) roles.push(role);
        else roles[existing] = role;
        return request.fulfill({ json: { ok: true, role, office_team: roles } });
      }
      if (method === 'DELETE' && path) {
        const id = path.slice(1);
        removed.push(id);
        if (removed.length === 1) return request.fulfill({ status: 403, json: { ok: false, error: 'Fixture removal denied' } });
        roles.splice(roles.findIndex(role => role.role_id === id), 1);
        return request.fulfill({ json: { ok: true, deleted: id !== 'existing', office_team: roles } });
      }
      unexpected.push(`${method} ${path}`);
      return request.abort();
    });

    await page.goto('/#ai-agents');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const pageBody = frame.locator('.jg-content').first();
    const tabs = pageBody.getByRole('tablist');
    const team = tabs.getByRole('tab', { name: /Digital Office Team/ });
    await team.click();
    await expect(pageBody.getByText('Build Your Digital Office Team')).toBeVisible();
    const root = await pageBody.evaluate(() => location.pathname + location.search);
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const snapshot = async (state: string) => report.push({route: 'ai-agents', frame: root, state, controls: await inventoryControls(pageBody)});
    const status = (message: string) => pageBody.getByRole('status').filter({ hasText: message });
    const card = (name: string) => pageBody.getByText(name, { exact: true }).locator('xpath=ancestor::*[contains(concat(" ", normalize-space(@class), " "), " jg-mh-store-card ")][1]');
    const existing = card('Existing fixture member');
    const duty = existing.getByRole('checkbox');
    await expect(duty).toBeChecked();
    await snapshot('Digital Office team with existing member');
    try {
      await duty.press('Space');
      await expect.poll(() => writes.length).toBe(1);
      await expect.soft(duty).toBeDisabled({ timeout: 1200 });
    } finally {
      releaseToggle();
    }
    await expect.soft(status('Fixture off-duty change denied')).toBeVisible({ timeout: 1500 });
    await expect(duty).toBeChecked();
    await existing.locator('.jg-mh-switch-row').click();
    await expect(duty).not.toBeChecked();
    await expect(status('is off-duty')).toBeVisible();
    await snapshot('Digital Office team member off-duty');
    await existing.locator('.jg-mh-switch-row').click();
    await expect(duty).toBeChecked();
    await expect(status('is back at their desk')).toBeVisible();
    await tabs.getByRole('tab', { name: 'Characters', exact: true }).click();
    await expect(tabs.getByRole('tab', { name: 'Characters', exact: true })).toHaveAttribute('aria-selected', 'true');
    await team.click();

    await pageBody.getByRole('button', { name: 'Hire Team Member', exact: true }).click();
    const create = pageBody.getByRole('button', { name: 'Add to Digital Office' });
    const title = pageBody.getByRole('textbox', { name: 'Role / Job Title' });
    const model = pageBody.getByRole('combobox', { name: 'Preferred Model (Optional)' });
    await expect(create).toBeDisabled();
    await expect(model.getByRole('option', { name: 'fixture-model', exact: true })).toBeAttached({ timeout: 4500 });
    expect(modelRequests).toBe(1);
    await title.fill('  Fixture Analyst  ');
    await selectAuditedOption(pageBody.getByRole('combobox', { name: 'Digital Office Desk Zone' }), 'research');
    await selectAuditedOption(model, 'fixture-model');
    await selectAuditedOption(pageBody.getByRole('combobox', { name: 'Character Persona (Optional)' }), 'fixture-persona');
    await pageBody.getByRole('textbox', { name: 'Mission / Responsibilities' }).fill('  Review disposable records  ');
    await pageBody.getByRole('textbox', { name: 'Allowed Tools (comma separated)' }).fill('read_file, memory_recall');
    await pageBody.getByRole('textbox', { name: 'Requires Your Approval For (comma separated)' }).fill('fixture_approval');
    await snapshot('Digital Office hire form populated');
    try {
      await create.click();
      await expect.poll(() => writes.length).toBe(4);
      await expect(title).toBeDisabled();
      await expect(existing.getByRole('button', { name: 'Edit' })).toBeDisabled();
      await expect(pageBody.getByRole('button', { name: 'Cancel', exact: true })).toBeDisabled();
    } finally {
      releaseHire();
    }
    await expect(status('Fixture hire rejected')).toBeVisible();
    await expect(title).toHaveValue('  Fixture Analyst  ');
    await expect(model).toHaveValue('fixture-model');
    await create.click();
    await expect(status('Saved Fixture Analyst')).toBeVisible();
    expect(writes.slice(3, 5)).toEqual(Array.from({ length: 2 }, () => ({
      title: 'Fixture Analyst', mission: 'Review disposable records', office_zone: 'research', default_model: 'fixture-model',
      character_id: 'fixture-persona', allowed_tools: 'read_file, memory_recall', requires_owner_approval_for: 'fixture_approval', enabled: true,
    })));

    const analyst = card('Fixture Analyst');
    await expect(analyst).toContainText('2 tools');
    await tabs.getByRole('tab', { name: 'Characters', exact: true }).click();
    const twoMembers = tabs.getByRole('tab', { name: 'Digital Office Team (2)', exact: true });
    await twoMembers.click();
    await expect(twoMembers).toHaveAttribute('aria-selected', 'true');
    await expect(analyst).toBeVisible();
    await analyst.getByRole('button', { name: 'Edit', exact: true }).click();
    const editingTitle = analyst.getByRole('textbox', { name: 'Job Title', exact: true });
    const save = analyst.getByRole('button', { name: 'Save to Office' });
    await editingTitle.fill('Cancel this replacement');
    await analyst.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(analyst.getByRole('button', { name: 'Edit', exact: true })).toBeVisible();
    expect(writes).toHaveLength(5);
    await analyst.getByRole('button', { name: 'Edit', exact: true }).click();
    await editingTitle.fill('');
    await expect(save).toBeDisabled();
    await editingTitle.fill('Fixture Analyst');
    await analyst.getByRole('textbox', { name: 'Mission', exact: true }).fill('Updated synthetic mission');
    await selectAuditedOption(analyst.getByRole('combobox', { name: 'Digital Office Desk Zone' }), 'studio');
    await selectAuditedOption(analyst.getByRole('combobox', { name: 'Preferred Model', exact: true }), '');
    await selectAuditedOption(analyst.getByRole('combobox', { name: 'Linked Character Card' }), '');
    await analyst.getByRole('textbox', { name: 'Allowed Tools', exact: true }).fill('read_file');
    await analyst.getByRole('textbox', { name: 'Requires Owner Approval For', exact: true }).fill('');
    await snapshot('Digital Office member editor');
    await save.click();
    await expect(analyst).toContainText('Updated synthetic mission');
    expect(writes.at(-1)).toMatchObject({
      role_id: 'fixture-analyst', mission: 'Updated synthetic mission', office_zone: 'studio',
      default_model: '', character_id: '', allowed_tools: 'read_file', requires_owner_approval_for: '',
    });
    await analyst.getByRole('button', { name: 'Edit', exact: true }).click();
    const remove = analyst.getByRole('button', { name: 'Remove', exact: true });
    await remove.click();
    await expect(status('Fixture removal denied')).toBeVisible();
    await expect(analyst).toBeVisible();
    await remove.click();
    await expect(status('Removed Fixture Analyst')).toBeVisible();
    await expect(analyst).toHaveCount(0);
    await existing.getByRole('button', { name: 'Edit', exact: true }).click();
    await existing.getByRole('button', { name: 'Remove', exact: true }).click();
    await expect(status('Existing fixture member was already removed')).toBeVisible();
    await expect(existing).toHaveCount(0);
    expect(removed).toEqual(['fixture-analyst', 'fixture-analyst', 'existing']);
    expect(unexpected).toEqual([]);

    await pageBody.getByRole('button', { name: 'Open Office', exact: true }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'ai-roster');
    await expect(nativeFeature(page).getByRole('button', { name: 'Run Step' })).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
