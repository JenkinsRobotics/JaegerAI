import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const route of ['tasks', 'config-tasks']) for (const width of [390, 565, 1440]) {
  test(`task submission preserves a newer draft and remains independent of files on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const requests: unknown[] = [];
    const goal = { id: 'fixture-goal', title: 'Fixture goal', status: 'active', description: 'Audit goal context' };
    const tasks = [
      { id: 'fixture-active', task: 'Active fixture task', status: 'running', kind: 'primary', created: 1700000000, result: '' },
      { id: 'fixture-helper', task: 'Completed fixture helper', status: 'completed', kind: 'helper', created: 1700000000, result: 'Fixture helper result delivered.' },
    ];
    let releaseFiles!: () => void;
    let releaseSubmit!: () => void;
    const filesPending = new Promise<void>(resolve => { releaseFiles = resolve; });
    const submitPending = new Promise<void>(resolve => { releaseSubmit = resolve; });
    await page.route('**/api/workspace', async request => {
      await filesPending;
      return request.fulfill({ json: { folder: '/fixture', files: [] } });
    });
    const work = () => ({
      state: { status: 'ready', ready: true, queued: 0, robot_name: 'Fixture agent', session: 'fixture-session' },
      tasks, goals: [goal], helpers_enabled: true, helper_active: 0, helper_limit: 2,
    });
    await page.route('**/api/workspace/work', request => request.fulfill({ json: work() }));
    await page.route(/\/api\/workspace\/(?:goals\/)?run$/, async request => {
      requests.push(request.request().postDataJSON());
      if (requests.length === 1) return request.fulfill({ status: 409, json: { error: 'Fixture rejected the task' } });
      if (requests.length === 2) await submitPending;
      const requestId = `fixture-saved-${requests.length}`;
      tasks.push({ id: requestId, task: 'Accepted fixture task', status: 'queued', kind: 'primary', created: 1700000000, result: '' });
      return request.fulfill({ json: { request_id: requestId } });
    });

    try {
      await page.goto(`/#${route}`);
      const space = page.locator('.page-body .workspace');
      const draft = space.getByRole('textbox', { name: 'Agent task' });
      const goalSelect = space.getByRole('combobox', { name: 'Task goal' });
      const filter = space.getByRole('combobox', { name: 'Filter work' });
      const assign = space.getByRole('button', { name: 'Assign task', exact: true });
      await expect(space.locator('.space-heading')).toContainText('Fixture agent');
      await expect(assign).toBeDisabled();
      const report = [{ route, frame: '/', state: 'page: Agent task form', controls: await inventoryControls(space) }];
      const activeTask = space.locator('[id="work-fixture-active"] summary');
      const helperTask = space.locator('[id="work-fixture-helper"] summary');

      await selectAuditedOption(filter, 'active');
      await expect(activeTask).toBeVisible();
      await expect(helperTask).toBeHidden();
      await activeTask.press('Enter');
      await expect(activeTask.locator('..').getByText('Waiting for a result…')).toBeVisible();
      await expect(activeTask.locator('..').getByRole('button', { name: 'Stop task', exact: true })).toBeVisible();
      await activeTask.press('Enter');
      await expect(activeTask.locator('..').getByText('Waiting for a result…')).toBeHidden();
      await selectAuditedOption(filter, 'helper');
      await expect(helperTask).toBeVisible();
      await expect(activeTask).toBeHidden();
      await helperTask.click();
      await expect(helperTask.locator('..').getByText('Fixture helper result delivered.')).toBeVisible();
      await expect(helperTask.locator('..').getByRole('button', { name: 'Review deliverables' })).toBeVisible();
      await helperTask.click();
      await expect(helperTask.locator('..').getByText('Fixture helper result delivered.')).toBeHidden();
      await selectAuditedOption(filter, 'primary');
      await expect(activeTask).toBeVisible();
      await selectAuditedOption(filter, 'all');

      await draft.fill('Initial task draft');
      await assign.click();
      await expect(space.getByRole('alert')).toHaveText('Fixture rejected the task');
      await expect(draft).toHaveValue('Initial task draft');
      await assign.click();
      await expect.poll(() => requests.length).toBe(2);
      await expect(assign).toBeDisabled();
      await selectAuditedOption(goalSelect, goal.id);
      await draft.fill('Follow-up goal draft');
      releaseSubmit();
      await expect(space.getByRole('status')).toContainText('Task queued');
      await expect.soft(draft).toHaveValue('Follow-up goal draft', { timeout: 2500 });
      await expect(goalSelect).toHaveValue(goal.id);
      await expect(assign).toBeEnabled({ timeout: 3000 });
      await assign.click();
      await expect.poll(() => requests).toEqual([
        { text: 'Initial task draft', session: 'fixture-session' },
        { text: 'Initial task draft', session: 'fixture-session' },
        { id: goal.id, instruction: 'Follow-up goal draft', session: 'fixture-session' },
      ]);
      await expect(draft).toHaveValue('');
      await expect(space.locator('[id="work-fixture-saved-3"] .work-status')).toHaveText('queued');
      await expect(assign).toBeEnabled();
      await draft.fill('Follow-up on a newly completed goal');
      goal.status = 'completed';
      await space.getByRole('button', { name: 'Refresh Agent space' }).click();
      await expect(goalSelect.locator(`option[value="${goal.id}"]`)).toHaveText('Selected goal unavailable');
      await expect(assign).toBeDisabled();
      await selectAuditedOption(goalSelect, '');
      await expect(assign).toBeEnabled();
      await expect(draft).toHaveValue('Follow-up on a newly completed goal');
      const longDraft = 'a'.repeat(4001);
      await draft.fill(longDraft);
      goal.status = 'active';
      await space.getByRole('button', { name: 'Refresh Agent space' }).click();
      await expect(goalSelect.locator(`option[value="${goal.id}"]`)).toHaveText(goal.title);
      await selectAuditedOption(goalSelect, goal.id);
      await expect(assign).toBeDisabled();
      await expect(space.getByText(/Shorten the draft/)).toBeVisible();
      await expect(draft).toHaveValue(longDraft);
      await selectAuditedOption(goalSelect, '');
      await expect(assign).toBeEnabled();
      report.push({ route, frame: '/', state: 'page: Agent task draft ready', controls: await inventoryControls(space.locator('.space-request')) });
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    } finally {
      releaseFiles();
      releaseSubmit();
    }
  });
}
