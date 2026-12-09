import { expect, inventoryControls, test } from './audit-fixture';

for (const route of ['workspace', 'config-workspace']) for (const width of [390, 565, 1440]) {
  test(`Workspace files load independently and preserve the latest selection on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const appearance = { size: 12, modified: 1700000000 };
    const visibleFiles = ['slow.txt', 'missing.txt', 'latest.md'];
    await page.route('**/api/workspace', request => request.fulfill({
      json: { folder: '/fixture/workspace', files: visibleFiles.map(path => ({ path, ...appearance })) },
    }));
    let releaseWork!: () => void;
    let releaseFirst!: () => void;
    let releaseDiscarded!: () => void;
    const workPending = new Promise<void>(resolve => { releaseWork = resolve; });
    const firstPending = new Promise<void>(resolve => { releaseFirst = resolve; });
    const discardedPending = new Promise<void>(resolve => { releaseDiscarded = resolve; });
    let delayWork = true;
    let slowOpens = 0;
    await page.route('**/api/workspace/work', async request => {
      await workPending;
      if (delayWork) return request.fulfill({ status: 503, json: { error: 'Fixture work summary unavailable' } });
      return request.fulfill({ json: {
        state: { status: 'ready', ready: true, queued: 0, robot_name: 'Fixture agent', session: 'fixture-session' },
        tasks: [], goals: [], helpers_enabled: false,
      } });
    });
    const asked: string[] = [];
    const saved: unknown[] = [];
    await page.route(url => url.pathname === '/api/workspace/file', async request => {
      if (request.request().method() === 'POST') {
        const { path, text, revision } = request.request().postDataJSON();
        saved.push({ path, text, revision });
        return request.fulfill({ json: { path, text, cut: false, revision: 'fixture-saved', read_only: false } });
      }
      const path = new URL(request.request().url()).searchParams.get('path')!;
      asked.push(path);
      if (path === 'slow.txt') await (++slowOpens === 1 ? firstPending : discardedPending);
      if (path === 'missing.txt') return request.fulfill({ status: 404, json: { error: 'Fixture file missing' } });
      const contents: Record<string, string> = {
        'slow.txt': 'Slow fixture content',
        'latest.md': '# Latest fixture content',
        'arrived.txt': 'Newly listed fixture content',
      };
      return request.fulfill({ json: {
        path, text: contents[path],
        cut: false, revision: path, read_only: false,
      } });
    });

    await page.goto(`/#${route}`);
    const space = page.locator('.page-body .workspace');
    const file = (name: string) => space.getByRole('button', { name: new RegExp(`^${name}`) });
    const tabs = space.getByRole('navigation', { name: 'Agent space views' });
    const tab = (name: string) => tabs.getByRole('button', { name, exact: true });
    const editor = space.getByRole('textbox', { name: 'File contents' });
    const content = space.locator('.workspace-preview');
    const back = space.getByRole('button', { name: 'Back to the workspace' });
    const newFile = space.getByRole('button', { name: 'New file', exact: true });
    const refresh = space.getByRole('button', { name: 'Refresh Agent space' });
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const capture = async (state: string) => report.push({ route, frame: '/', state, controls: await inventoryControls(space) });
    const expectRead = (path: string, count: number) => expect.poll(() => asked.filter(value => path === value).length).toBe(count);
    const waitForRead = (path: string) => page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname === '/api/workspace/file' && url.searchParams.get('path') === path;
    });
    const settleRead = async (pending: ReturnType<typeof waitForRead>) => {
      const response = await pending;
      expect(response.ok()).toBe(true);
      await response.finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    };

    try {
      await expect(file('slow.txt')).toBeVisible({ timeout: 4500 });
      visibleFiles.push('arrived.txt');
      await expect(file('arrived.txt')).toBeVisible({ timeout: 6500 });
      await capture('page: Files while work summary is loading');
      await file('missing.txt').click();
      await expect(space.getByRole('alert')).toContainText('Fixture file missing');
      await expect(file('latest.md')).toBeEnabled();
      await file('slow.txt').click();
      await expectRead('slow.txt', 1);
      await file('latest.md').click();
      await expect(content.getByRole('heading', { name: 'Latest fixture content' })).toBeVisible();
      const lateResponse = waitForRead('slow.txt');
      releaseFirst();
      await settleRead(lateResponse);
      await expect(content.getByRole('heading', { name: 'Latest fixture content' })).toBeVisible();
      await capture('page: Markdown file preview');
      await back.click();
      await file('slow.txt').click();
      await expectRead('slow.txt', 2);
      await newFile.click();
      await editor.fill('Draft written while a file preview was pending');
      const discarded = waitForRead('slow.txt');
      releaseDiscarded();
      await settleRead(discarded);
      await expect(editor).toHaveValue('Draft written while a file preview was pending');
      await expect(space.getByRole('textbox', { name: 'Workspace file name' })).toHaveValue('');
      await space.getByRole('textbox', { name: 'Workspace file name' }).fill('fixture-new.txt');
      await space.getByRole('button', { name: 'Save file', exact: true }).click();
      await expect(space.getByRole('status')).toContainText('File saved');
      await expect(refresh).toBeEnabled();
      expect(saved).toEqual([{ path: 'fixture-new.txt', text: 'Draft written while a file preview was pending', revision: null }]);
      await back.click();
      await expect(editor).toHaveCount(0);
      await file('arrived.txt').click();
      await expect(content).toHaveText('Newly listed fixture content');
      await back.click();
      await file('latest.md').click();
      await expect(content.getByRole('heading', { name: 'Latest fixture content' })).toBeVisible();
      releaseWork();
      if (route === 'workspace') {
        await tab('Tasks').click();
      } else {
        await expect(tabs).toBeHidden();
        await space.getByRole('button', { name: 'Ask agent', exact: true }).click();
        await expect(space.getByRole('textbox', { name: 'Agent task' })).toHaveValue('Review the file workspace/latest.md and help me with it.');
      }
      await expect(space.getByRole('alert')).toContainText('Fixture work summary unavailable');
      await expect(space.getByRole('button', { name: 'Assign task' })).toBeDisabled();
      if (route === 'workspace') {
        await tab('Files').click();
        await expect(content.getByRole('heading', { name: 'Latest fixture content' })).toBeVisible();
      }
      delayWork = false;
      await refresh.click();
      await expect(space.getByRole('alert')).toHaveCount(0);
      await expect(space.locator('.space-heading')).toContainText('Fixture agent');
      if (route === 'workspace') {
        await tab('Goals').click();
        await expect(space.getByRole('button', { name: 'New goal', exact: true })).toBeVisible();
        await tab('Files').click();
        report.push({ route, frame: '/', state: 'page: Agent space file navigation', controls: await inventoryControls(tabs) });
        for (const [name, destination] of [
          ['Work board', 'board'], ['Agent OEE', 'efficiency'], ['Sub-agents', 'subagents'],
          ['Autonomy', 'cadence'], ['Proposals', 'proposals'],
        ]) {
          await tab(name).click();
          await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', destination);
          await page.goBack();
          await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
        }
      }
    } finally {
      releaseWork();
      releaseFirst();
      releaseDiscarded();
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
