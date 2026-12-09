import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

const widths = [390, 565, 1440];

for (const width of widths) {
  test(`Avatar visibility survives refresh at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      if (localStorage.getItem('agent-avatar-visible') === null) localStorage.setItem('agent-avatar-visible', '0');
    });
    await page.route('**/v1/system/modules', route => route.fulfill({ json: { modules: {} } }));
    await page.route('**/api/avatar', route => route.fulfill({ json: { url: '', error: '', status: '', catalog: [] } }));
    await page.goto('/#chat');
    const openViews = page.getByRole('button', { name: 'New chat or view', exact: true });
    const menu = page.getByRole('dialog', { name: 'New chat or view', exact: true });
    const toggle = menu.getByRole('button', { name: 'Avatar', exact: true });
    const avatar = page.getByRole('region', { name: 'Avatar', exact: true });
    await openViews.click();
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    const report = [{ route: 'chat', frame: '/', state: 'dialog: Avatar view off', controls: await inventoryControls(menu) }];
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Escape');
    await expect(avatar).toBeVisible();
    await page.reload();
    await expect(avatar).toBeVisible({ timeout: 3000 });
    await openViews.click();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
    report.push({ route: 'chat', frame: '/', state: 'dialog: Avatar view on', controls: await inventoryControls(menu) });
    await page.keyboard.press('Escape');
    await avatar.getByRole('button', { name: 'Close the avatar view', exact: true }).click();
    await expect(avatar).toBeHidden();
    await page.reload();
    await expect(avatar).toBeHidden();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Chat Activity and Workspace controls stay reachable at ${width}px`, async ({ page }, info) => {
    const diff = '--- /dev/null\n+++ b/notes/pane-fixture.txt\n@@ -0,0 +1 @@\n+fixture output';
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('agent-avatar-visible', '0');
      Object.defineProperty(navigator, 'clipboard', {
        value: { writeText: async (value: string) => sessionStorage.setItem('auditActivityClipboard', value) },
      });
    });
    await page.route('**/api/conversation', async route => {
      const response = await route.fetch();
      const conversation = await response.json();
      const request_id = 'audit-pane-activity';
      const activity = [
        { request_id, event: 'user', text: 'Fixture Activity audit' },
        { request_id, event: 'tool', text: 'run_python', data: { call_id: 'cmd', phase: 'start', arguments: { code: 'print("fixture command")' } } },
        { request_id, event: 'tool', text: 'write_file', data: { call_id: 'file', phase: 'result', files: [{ path: 'notes/pane-fixture.txt', kind: 'created', diff, added: 1, removed: 0 }] } },
        { request_id, event: 'error', text: 'Fixture reported an error' },
      ];
      await route.fulfill({ response, json: { ...conversation, activity } });
    });
    await page.goto('/#chat');
    const openViews = page.getByRole('button', { name: 'New chat or view', exact: true });
    const menu = page.getByRole('dialog', { name: 'New chat or view', exact: true });
    const showActivity = menu.getByRole('button', { name: 'Activity', exact: true });
    await openViews.click();
    await showActivity.click();
    await expect(showActivity).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Escape');
    const activity = page.getByRole('region', { name: 'Activity', exact: true });
    const filter = activity.getByRole('combobox', { name: 'Activity filter' });
    const search = activity.getByRole('searchbox', { name: 'Search activity' });
    const activityTools = activity.locator('.activity-tree');
    await expect(activityTools.getByText('Fixture Activity audit', { exact: true })).toBeVisible();
    const report = [{ route: 'chat', frame: '/', state: 'pane: Activity filters', controls: await inventoryControls(activity) }];
    const turn = activityTools.locator('details.activity-turn');
    const turnSummary = turn.locator(':scope > summary');
    const command = activityTools.locator('details.activity-tool').filter({ hasText: 'Command · print("fixture command")' });
    const note = activityTools.locator('details.activity-note').filter({ hasText: 'Error' });
    const copy = async (name: string, value: string) => {
      const button = activityTools.getByRole('button', { name, exact: true }).filter({ visible: true });
      await button.click();
      await expect(button).toHaveText('Copied');
      expect(await page.evaluate(() => sessionStorage.getItem('auditActivityClipboard'))).toBe(value);
    };
    await expect(turn).toHaveAttribute('open', '');
    await turnSummary.press('Enter');
    await expect(turn).not.toHaveAttribute('open', '');
    await turnSummary.press('Space');
    await expect(turn).toHaveAttribute('open', '');
    const commandSummary = command.locator(':scope > summary');
    await commandSummary.click();
    await expect(command).toHaveAttribute('open', '');
    report.push({ route: 'chat', frame: '/', state: 'pane: Activity command expanded', controls: await inventoryControls(command) });
    await copy('Copy command', 'print("fixture command")');
    await commandSummary.click();
    await expect(command).not.toHaveAttribute('open', '');
    const noteSummary = note.locator(':scope > summary');
    await noteSummary.click();
    await expect(note.getByText('Fixture reported an error', { exact: true })).toBeVisible();
    report.push({ route: 'chat', frame: '/', state: 'pane: Activity error expanded', controls: await inventoryControls(note) });
    await copy('Copy error', 'Fixture reported an error');
    await noteSummary.click();
    await expect(note).not.toHaveAttribute('open', '');
    for (const [option, visible] of [
      ['Commands', 'Command · print("fixture command")'], ['Files', 'Tool · write_file'],
      ['Errors', 'Error'], ['Tools', 'Command · print("fixture command")'], ['All', 'Tool · write_file'],
    ]) {
      await selectAuditedOption(filter, option);
      await expect(activityTools.locator('.activity-step > summary').filter({ hasText: visible })).toBeVisible();
    }
    await search.fill('no activity matches this query');
    await expect(activityTools.getByText('No activity matches these filters.')).toBeVisible();
    await search.fill('pane-fixture.txt');
    const writeDetails = activityTools.locator('details.activity-tool').filter({ hasText: 'Tool · write_file' });
    await writeDetails.locator(':scope > summary').click();
    await expect(writeDetails).toHaveAttribute('open', '');
    const file = writeDetails.locator('details.activity-file');
    const fileSummary = file.locator(':scope > summary');
    const preview = file.getByRole('region', { name: 'Changes to notes/pane-fixture.txt' });
    await expect(preview.getByText('+fixture output', { exact: true })).toBeVisible();
    await fileSummary.click();
    await expect(preview).toBeHidden();
    await fileSummary.press('Enter');
    await expect(preview).toBeVisible();
    await copy('Copy diff', diff);
    const raw = writeDetails.locator('summary').filter({ hasText: 'Arguments & result' });
    report.push({ route: 'chat', frame: '/', state: 'pane: Activity tool details', controls: await inventoryControls(writeDetails) });
    await raw.click();
    await expect(raw.locator('..')).toHaveAttribute('open', '');
    await search.clear();
    await page.getByRole('button', { name: 'Hide activity', exact: true }).click();
    await expect(activity).toBeHidden();

    await openViews.click();
    await menu.getByRole('button', { name: 'Workspace', exact: true }).click();
    await page.keyboard.press('Escape');
    const workspace = page.getByRole('region', { name: 'Workspace', exact: true });
    const nav = workspace.getByRole('navigation', { name: 'Agent space views' });
    const files = workspace.getByRole('searchbox', { name: 'Search the workspace' });
    await expect(files).toBeVisible();
    report.push({ route: 'chat', frame: '/', state: 'pane: Workspace files', controls: await inventoryControls(workspace) });
    await files.fill('no matching audit file');
    await expect(workspace.getByRole('heading', { name: 'No matching files' })).toBeVisible();
    await files.clear();
    const listing = page.waitForResponse(response => new URL(response.url()).pathname === '/api/workspace');
    await workspace.getByRole('button', { name: 'Refresh Agent space' }).click();
    expect((await listing).ok()).toBe(true);
    await workspace.getByRole('button', { name: 'New file', exact: true }).click();
    await expect(workspace.getByRole('textbox', { name: 'Workspace file name' })).toBeEditable();
    await workspace.getByRole('button', { name: 'Back to the workspace', exact: true }).click();
    await nav.getByRole('button', { name: 'Tasks', exact: true }).click();
    await expect(workspace.getByRole('textbox', { name: 'Agent task' })).toBeVisible();
    await nav.getByRole('button', { name: 'Goals', exact: true }).click();
    await expect(workspace.getByRole('button', { name: 'New goal' })).toBeVisible();
    await nav.getByRole('button', { name: 'Files', exact: true }).click();
    await expect(files).toBeVisible();
    for (const [name, route] of [
      ['Work board', 'board'], ['Agent OEE', 'efficiency'], ['Sub-agents', 'subagents'], ['Autonomy', 'cadence'], ['Proposals', 'proposals'],
    ]) {
      await nav.getByRole('button', { name, exact: true }).click();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
      await page.goto('/#chat');
      await expect(files).toBeVisible();
    }
    await page.getByRole('button', { name: 'Context', exact: true }).click();
    await page.getByRole('dialog', { name: 'Context', exact: true }).getByRole('button', { name: 'Tasks & helpers', exact: true }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'tasks');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
