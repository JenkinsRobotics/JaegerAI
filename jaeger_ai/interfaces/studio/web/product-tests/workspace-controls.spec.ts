import { readFile } from 'node:fs/promises';
import { expect, selectAuditedOption, test } from './audit-fixture';

for (const route of ['workspace', 'config-workspace']) for (const width of [390, 565, 1440]) {
  test(`Workspace files reopen and protect concurrent edits on ${route} at ${width}px`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', {
        value: { writeText: async (value: string) => sessionStorage.setItem('audit-clipboard', value) },
      });
    });
    await page.goto(`/#${route}`);
    const workspace = page.locator('.page-body .workspace');
    const filename = `notes/workspace-audit-${route}-${width}.txt`;
    const file = workspace.getByRole('button', { name: new RegExp(`^${filename}\\b`) });
    const editor = workspace.getByRole('textbox', { name: 'File contents' });
    const save = workspace.getByRole('button', { name: 'Save file' });
    const edit = workspace.getByRole('button', { name: 'Edit file' });
    const back = workspace.getByRole('button', { name: 'Back to the workspace' });

    await test.step('Preview and download a Gateway artifact', async () => {
      await workspace.getByRole('button', { name: /^outputs\/workspace-audit-report\.txt/ }).click();
      await expect(workspace.locator('.workspace-preview')).toHaveText('Gateway-only workspace audit artifact.');
      await expect(edit).toBeDisabled();
      const download = page.waitForEvent('download');
      await workspace.getByRole('link', { name: 'Download', exact: true }).click();
      expect(await readFile(await (await download).path(), 'utf8')).toBe('Gateway-only workspace audit artifact.');
      await back.click();
    });

    await test.step('Create a file, reload the draft, and reopen it from the listing', async () => {
      await workspace.getByRole('button', { name: 'New file' }).click();
      await expect(save).toBeDisabled();
      await workspace.getByLabel('Workspace file name').fill(filename);
      await editor.fill('Original isolated workspace text.');
      await page.reload();
      await expect(editor).toHaveValue('Original isolated workspace text.');
      await save.click();
      await expect(workspace.getByRole('status')).toContainText('File saved');
      await back.click();
      await file.click();
      await edit.click();
      await expect(workspace.getByLabel('Workspace file name')).not.toBeEditable();
      await editor.fill('Updated after reopening.');
      await save.click();
      await expect(workspace.getByRole('status')).toContainText('File saved');
      await expect(workspace.locator('.workspace-preview')).toHaveText('Updated after reopening.');
    });

    await test.step('Preserve the draft when another writer saves first', async () => {
      await edit.click();
      await editor.fill('Unsaved audit edit.');
      const current = await page.request.get('/api/workspace/file', { params: { path: filename } });
      expect(current.ok()).toBe(true);
      const changed = await page.request.post('/api/workspace/file', {
        headers: { Origin: new URL(baseURL!).origin, 'X-Jaeger-Request': '1' },
        data: { path: filename, text: 'Concurrent fixture edit.', revision: (await current.json()).revision },
      });
      expect(changed.ok()).toBe(true);
      await save.click();
      await expect(workspace.getByRole('alert')).toContainText('changed');
      await expect(editor).toHaveValue('Unsaved audit edit.');
      page.once('dialog', dialog => dialog.dismiss());
      await back.click();
      await expect(editor).toBeVisible();
      page.once('dialog', dialog => dialog.accept());
      await back.click();
      await expect(editor).toBeHidden();
    });

    await test.step('Refresh, search, download, copy the path, and prepare an agent task', async () => {
      await workspace.getByRole('button', { name: 'Refresh Agent space' }).click();
      const search = workspace.getByRole('searchbox', { name: 'Search the workspace' });
      await search.fill('no matching audit file');
      await expect(workspace.getByRole('heading', { name: 'No matching files' })).toBeVisible();
      await search.clear();
      const download = page.waitForEvent('download');
      await workspace.getByRole('link', { name: `Download ${filename}` }).click();
      const downloadedPath = await (await download).path();
      expect(await readFile(downloadedPath!, 'utf8')).toBe('Concurrent fixture edit.');
      await workspace.getByRole('button', { name: 'Copy path' }).click();
      await expect(workspace.getByRole('status')).toContainText('Workspace path copied.');
      const listing = await page.request.get('/api/workspace');
      expect(await page.evaluate(() => sessionStorage.getItem('audit-clipboard'))).toBe((await listing.json()).folder);
      await workspace.getByRole('button', { name: `Ask agent about ${filename}` }).click();
      await expect(workspace.getByRole('textbox', { name: 'Agent task' })).toHaveValue(`Review the file workspace/${filename} and help me with it.`);
    });
  });

}

for (const width of [390, 565, 1440]) {
  test(`Goal controls preserve planned status, notes and the Gateway checkpoint at ${width}px`, async ({ page, baseURL }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#workspace');
    const workspace = page.locator('.page-body .workspace');
    const nav = workspace.getByRole('navigation', { name: 'Agent space views' });
    await nav.getByRole('button', { name: 'Goals', exact: true }).click();
    await workspace.getByRole('button', { name: 'New goal' }).click();
    const title = workspace.getByLabel('Goal title');
    const notes = workspace.getByLabel('Goal notes');
    const save = workspace.getByRole('button', { name: 'Save goal' });
    await expect(save).toBeDisabled();
    const goalTitle = `Audit goal draft ${width}`;
    await title.fill(goalTitle);
    await notes.fill('Preserve these exact notes.');
    await save.click();
    const goal = workspace.getByRole('article').filter({ has: page.getByRole('heading', { name: goalTitle, exact: true }) });
    await expect(goal.locator('[data-status]')).toHaveText('planned');

    const getGoal = async () => {
      const r = await page.request.get('/v1/memory/goals');
      expect(r.ok()).toBe(true);
      const { goals } = await r.json();
      return goals.find((row: { title: string }) => row.title === goalTitle);
    };
    const original = await getGoal();
    const checkpoint = { evidence: 'Synthetic saved checkpoint' };
    const seeded = await page.request.post('/v1/memory/goals', {
      headers: { Origin: new URL(baseURL!).origin, 'X-Jaeger-Request': '1' },
      data: { ...original, checkpoint },
    });
    expect(seeded.ok()).toBe(true);

    await goal.getByRole('button', { name: 'Edit goal' }).click();
    await expect(notes).toHaveValue('Preserve these exact notes.');
    await notes.fill('Draft that should be cancelled.');
    await workspace.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(goal).toContainText('Preserve these exact notes.');
    await goal.getByRole('button', { name: 'Edit goal' }).click();
    await notes.fill('Revised audit goal notes.');
    await save.click();
    await expect(goal).toContainText('Revised audit goal notes.');
    for (const [button, status] of [
      ['Activate goal', 'active'], ['Pause goal', 'paused'],
      ['Mark complete', 'completed'], ['Reopen goal', 'planned'],
    ]) {
      await goal.getByRole('button', { name: button, exact: true }).click();
      await expect(goal.locator('[data-status]')).toHaveText(status);
      expect((await getGoal()).checkpoint).toEqual(checkpoint);
    }
    await goal.getByText('0 linked tasks', { exact: true }).click();
    await expect(goal.getByText('No steps assigned yet.')).toBeVisible();
    await goal.getByRole('button', { name: 'Work on goal' }).click();
    await expect(workspace.getByLabel('Task goal')).toHaveValue(original.goal_id);
    const filter = workspace.getByLabel('Filter work');
    for (const value of ['active', 'primary', 'helper', 'all']) {
      await selectAuditedOption(filter, value);
    }
  });
}
