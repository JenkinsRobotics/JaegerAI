import { readFile } from 'node:fs/promises';
import { expect, inventoryControls, test } from './audit-fixture';

const filenames = ['slow.txt', 'missing.txt', 'latest.md', 'arrived.txt'];
const instruction = (path: string) => `Review the file workspace/${path} and help me with it.`;

test('Assign task from a Workspace file in Main Chat and see the Gateway file receipt', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  const selected = await page.request.post('/api/chat/main', {
    headers: { Origin: new URL(baseURL!).origin, 'X-Jaeger-Request': '1' },
    data: {},
  });
  expect(selected.ok()).toBe(true);
  expect((await selected.json()).state.session).toBe('gateway-sess_jaeger_chat');
  await page.goto('/#workspace');
  const workspace = page.locator('.page-body .workspace');
  const path = 'outputs/workspace-audit-report.txt';
  const ask = workspace.getByRole('button', { name: `Ask agent about ${path}`, exact: true });
  const assign = workspace.getByRole('button', { name: 'Assign task', exact: true });
  await ask.click();
  await expect(workspace.getByRole('textbox', { name: 'Agent task' })).toHaveValue(instruction(path));
  const [response] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/workspace/run')),
    assign.click(),
  ]);
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON()).toEqual({
    text: instruction(path), session: 'gateway-sess_jaeger_chat',
  });
  const { request_id } = await response.json();
  expect(request_id).toBeTruthy();
  const receipt = workspace.locator(`[id="work-${request_id}"]`);
  await receipt.locator('summary').click();
  await expect(receipt.locator('.work-status')).toHaveText(/^(completed|failed|incomplete)$/, { timeout: 15000 });
  await expect(receipt).toContainText('Workspace file receipt: Gateway-only workspace audit artifact.');
  await expect(receipt.locator('.work-status')).toHaveText('completed');
});

for (const route of ['workspace', 'config-workspace']) for (const width of [390, 565, 1440]) {
  test(`Workspace downloads and file task drafts are safe on ${route} at ${width}px`, async ({ page, baseURL }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const headers = { Origin: new URL(baseURL!).origin, 'X-Jaeger-Request': '1' };
    for (const path of filenames) {
      const existing = await page.request.get('/api/workspace/file', { params: { path } });
      if (existing.ok()) continue;
      const created = await page.request.post('/api/workspace/file', {
        headers, data: { path, text: `Fixture bytes from ${path}`, revision: null },
      });
      expect(created.ok()).toBe(true);
    }
    const missing = await page.request.get('/api/workspace/download', { params: { path: `missing-audit-${route}-${width}.txt` } });
    expect(missing.status()).toBe(404);
    await page.route('**/api/workspace', request => request.fulfill({ json: {
      folder: '/fixture/workspace',
      files: filenames.map(path => ({ path, size: 12, modified: 1700000000 })),
    } }));
    await page.route('**/api/workspace/work', request => request.fulfill({ json: {
      state: { status: 'ready', ready: true, queued: 0, robot_name: 'Fixture agent', session: 'fixture-session' },
      tasks: [], goals: [], helpers_enabled: false,
    } }));
    const openPath = (url: string) => new URL(url).searchParams.get('path');
    let releaseSave!: () => void;
    const saving = new Promise<void>(resolve => { releaseSave = resolve; });
    const writes: unknown[] = [];
    await page.route('**/api/workspace/file?*', request => request.fulfill({ json: {
      path: openPath(request.request().url()), text: 'Fixture file draft', revision: 'fixture-r1', cut: false, read_only: false,
    } }));
    await page.route('**/api/workspace/file', async request => {
      writes.push(request.request().postDataJSON());
      await saving;
      const { path, text } = request.request().postDataJSON();
      return request.fulfill({ json: { path, text, revision: 'fixture-r2', cut: false, read_only: false } });
    });

    await page.goto(`/#${route}`);
    const workspace = page.locator('.page-body .workspace');
    const fileList = workspace.locator('.workspace-files');
    const report = [];
    for (const path of filenames) {
      const link = fileList.getByRole('link', { name: `Download ${path}`, exact: true });
      const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
      expect(download.suggestedFilename()).toBe(path);
      expect(await readFile(await download.path(), 'utf8')).toBe(`Fixture bytes from ${path}`);
    }
    report.push({ route, frame: '/', state: 'page: Workspace file actions', controls: await inventoryControls(fileList) });

    const goToFiles = async () => {
      if (route === 'workspace') {
        await workspace.getByRole('button', { name: 'Files', exact: true }).click();
      } else {
        // The Files settings route hides the tab bar, so return via its direct entry.
        await page.reload();
      }
    };
    const task = workspace.getByRole('textbox', { name: 'Agent task' });
    for (const path of filenames) {
      await fileList.getByRole('button', { name: `Ask agent about ${path}`, exact: true }).click();
      await expect(task).toHaveValue(instruction(path));
      await task.clear();
      await goToFiles();
    }
    await fileList.getByRole('button', { name: /^latest\.md\b/ }).click();
    const ask = workspace.getByRole('button', { name: 'Ask agent', exact: true });
    await expect(ask).toBeEnabled();
    report.push({ route, frame: '/', state: 'page: Preview file actions', controls: await inventoryControls(workspace.locator('.workspace-bar')) });
    await ask.click();
    await expect(task).toHaveValue(instruction('latest.md'));
    if (route === 'workspace') {
      await task.fill('Keep this unsent task.');
      await goToFiles();
      await ask.click();
      await expect.soft(task).toHaveValue(`Keep this unsent task.\n\n${instruction('latest.md')}`, { timeout: 2500 });
    }
    await goToFiles();
    if (route === 'config-workspace') await fileList.getByRole('button', { name: /^latest\.md\b/ }).click();
    await workspace.getByRole('button', { name: 'Edit file', exact: true }).click();
    const editor = workspace.getByRole('textbox', { name: 'File contents' });
    const save = workspace.getByRole('button', { name: 'Save file', exact: true });
    await editor.fill('First draft for saving');
    try {
      await save.click();
      await expect.poll(() => writes).toEqual([{ path: 'latest.md', text: 'First draft for saving', revision: 'fixture-r1' }]);
      await editor.fill('New edits while waiting');
    } finally {
      releaseSave();
    }
    await expect(workspace.getByRole('status')).toContainText('File saved');
    await expect(editor).toHaveValue('New edits while waiting', { timeout: 2500 });
    await save.click();
    await expect(workspace.locator('.workspace-preview')).toHaveText('New edits while waiting');
    expect(writes.at(-1)).toEqual({ path: 'latest.md', text: 'New edits while waiting', revision: 'fixture-r2' });
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const route of ['workspace', 'config-workspace']) for (const width of [390, 565, 1440]) {
  test(`The Gateway artifact can be opened, downloaded and referenced on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const workspace = page.locator('.page-body .workspace');
    const file = 'outputs/workspace-audit-report.txt';
    const content = 'Gateway-only workspace audit artifact.';
    const row = workspace.locator('.workspace-file').filter({ has: page.getByTitle(file, { exact: true }) });
    const link = row.getByRole('link', { name: `Download ${file}`, exact: true });
    const [download] = await Promise.all([page.waitForEvent('download', { timeout: 6000 }), link.click({ timeout: 6000 })]);
    expect(await readFile(await download.path(), 'utf8')).toBe(content);
    await row.getByTitle(file, { exact: true }).click();
    await expect(workspace.locator('.workspace-preview')).toHaveText(content);
    await workspace.getByRole('button', { name: 'Back to the workspace' }).click();
    await row.getByRole('button', { name: `Ask agent about ${file}`, exact: true }).click();
    await expect(workspace.getByRole('textbox', { name: 'Agent task' })).toHaveValue(instruction(file));
  });
}
