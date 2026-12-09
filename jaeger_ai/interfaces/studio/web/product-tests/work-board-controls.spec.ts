import { confirmAuditedSelection, expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const route of ['board', 'config-board']) for (const width of [390, 565, 1440]) {
  test(`Work board creates, edits and removes a fixture card on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const title = `Audit card ${info.testId.slice(-8)}`;
    const tile = page.getByRole('button', { name: new RegExp(`^${title}`) });
    const details = page.getByRole('region', { name: 'Selected card' });
    const editor = page.locator('form').filter({ has: page.getByLabel('Card title') });
    const layouts = page.getByRole('group', { name: 'Board layout' });
    const filters = page.getByRole('group', { name: 'Filter board' });
    const search = page.getByRole('searchbox', { name: 'Search board' });
    const board = page.locator('.work-section').filter({ has: search });
    await expect(search).toBeVisible();
    const report = [{ route, frame: '/', state: 'Loaded Work board', controls: await inventoryControls(board) }];

    await test.step('Create card with editable fields', async () => {
      await page.getByRole('button', { name: 'New card', exact: true }).click();
      const save = editor.getByRole('button', { name: 'Save card' });
      await expect(save).toBeDisabled();
      await editor.getByLabel('Card title').fill(title);
      await editor.getByLabel('Instructions').fill('Confirm the synthetic checklist.');
      await selectAuditedOption(editor.getByLabel('Priority'), 'high');
      const due = editor.getByLabel('Due date');
      await due.fill('2099-01-20');
      await confirmAuditedSelection(due, '2099-01-20');
      await selectAuditedOption(editor.getByLabel('Linked goal'), '');
      await editor.getByLabel('Progress notes').fill('Synthetic receipt notes.');
      await editor.getByLabel('Tags').fill('audit, fixture');
      report.push({ route, frame: '/', state: 'Work board editing a new card', controls: await inventoryControls(editor) });
      await save.click();
      await expect(details.getByRole('heading', { name: title })).toBeVisible();
      await expect(tile).toContainText('High priority');
    });

    await test.step('Edit, cancel changes and toggle automatic pickup while in Inbox', async () => {
      const column = details.getByRole('combobox', { name: 'Move card to' });
      await expect(column).toHaveValue('backlog');
      const automatic = details.getByRole('checkbox', { name: /Allow automatic pickup/ });
      let save = page.waitForResponse(response => response.url().endsWith('/api/work/cards/save'));
      await automatic.click();
      expect((await save).ok()).toBe(true);
      await expect(automatic).toBeChecked();
      save = page.waitForResponse(response => response.url().endsWith('/api/work/cards/save'));
      await automatic.click();
      expect((await save).ok()).toBe(true);
      await expect(automatic).not.toBeChecked();
      report.push({ route, frame: '/', state: 'Work board card selected', controls: await inventoryControls(details) });
      const edit = details.getByRole('button', { name: 'Edit card' });
      await edit.click();
      await expect(editor.getByLabel('Due date')).toHaveValue('2099-01-20');
      await expect(editor.getByLabel('Tags')).toHaveValue('audit, fixture');
      await editor.getByLabel('Progress notes').fill('Unsaved notes');
      await editor.getByRole('button', { name: 'Cancel', exact: true }).click();
      await expect(details).toContainText('Synthetic receipt notes.');
      await edit.click();
      await editor.getByLabel('Progress notes').fill('Saved audit notes.');
      await editor.getByRole('button', { name: 'Save card' }).click();
      await expect(details).toContainText('Saved audit notes.');
    });

    await test.step('Move card and apply each board filter and layout', async () => {
      const next = page.getByRole('region', { name: 'Next column' });
      const move = details.getByRole('combobox', { name: 'Move card to' });
      if (route === 'board' && width === 565) await tile.dragTo(next);
      else await selectAuditedOption(move, 'ready');
      await expect(next).toContainText(title);
      await selectAuditedOption(move, 'blocked');
      const waiting = page.getByRole('region', { name: 'Waiting column' });
      await expect(waiting.getByRole('button', { name: new RegExp(`^${title}`) })).toBeVisible();
      for (const filter of ['Today', 'Inbox', 'Next', 'Done', 'Waiting', 'All work']) {
        const button = filters.getByRole('button', { name: filter, exact: true });
        await button.click();
        await expect(button).toHaveAttribute('aria-pressed', 'true');
        await expect(tile).toHaveCount(['Waiting', 'All work'].includes(filter) ? 1 : 0);
      }
      await search.fill('no fixture title matches');
      await expect(tile).toHaveCount(0);
      await search.fill('fixture');
      await expect(tile).toHaveCount(1);
      await search.clear();
      const type = page.getByRole('combobox', { name: 'Work type' });
      for (const option of await type.locator('option').evaluateAll(options => options.map(option => (option as HTMLOptionElement).value))) {
        await selectAuditedOption(type, option);
      }
      await selectAuditedOption(type, 'all');
      await layouts.getByRole('button', { name: 'List', exact: true }).click();
      await expect(page.locator('.board-list').getByRole('button', { name: new RegExp(`^${title}`) })).toBeVisible();
      await page.reload();
      await expect(layouts.getByRole('button', { name: 'List', exact: true })).toHaveAttribute('aria-pressed', 'true');
      await layouts.getByRole('button', { name: 'Kanban', exact: true }).click();
      await expect(waiting).toContainText(title);
    });

    await test.step('Close details, dismiss and confirm deletion', async () => {
      await tile.click();
      await details.getByRole('button', { name: 'Close details' }).click();
      await expect(details).toBeHidden();
      await tile.click();
      const remove = details.getByRole('button', { name: 'Delete card' });
      page.once('dialog', dialog => dialog.dismiss());
      await remove.click();
      await expect(details).toBeVisible();
      page.once('dialog', dialog => dialog.accept());
      await remove.click();
      await expect(tile).toHaveCount(0);
      await expect(details).toBeHidden();
    });
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Project intake saves sources and reports assignment errors on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const form = page.locator('form').filter({ has: page.getByLabel('Project name') });
    const open = page.getByRole('button', { name: 'Project work', exact: true });
    await open.click();
    await form.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(form).toBeHidden();
    await open.click();
    const save = form.getByRole('button', { name: 'Save project work' });
    await expect(save).toBeDisabled();
    await form.getByLabel('Project name').fill('Synthetic UI audit project');
    await form.getByLabel('Sources').fill('office-brief.txt');
    await form.getByLabel('Desired outcome').fill('Summarize the fixture file.');
    const report = [{ route, frame: '/', state: 'Work board project intake', controls: await inventoryControls(form) }];
    await save.click();
    const selected = page.getByRole('region', { name: 'Selected card' });
    await expect(selected.getByRole('heading', { name: 'Synthetic UI audit project' })).toBeVisible();
    await expect(selected).toContainText('office-brief.txt');
    await expect(selected).toContainText('Summarize the fixture file.');
    await expect(selected.getByRole('combobox', { name: 'Move card to' })).toHaveValue('ready');
    await page.route('**/api/work/cards/run', route => route.fulfill({ status: 409, json: { error: 'Audit assignment conflict' } }), { times: 1 });
    await selected.getByRole('button', { name: 'Assign task' }).click();
    await expect(page.getByRole('alert')).toContainText('Audit assignment conflict');
    await expect(selected.getByRole('button', { name: 'Assign task' })).toBeEnabled();
    await expect(selected).toContainText('0 assigned runs');
    report.push({ route, frame: '/', state: 'Work board project assignment rejected', controls: await inventoryControls(selected) });
    page.once('dialog', dialog => dialog.accept());
    await selected.getByRole('button', { name: 'Delete card' }).click();
    await expect(selected).toBeHidden();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
