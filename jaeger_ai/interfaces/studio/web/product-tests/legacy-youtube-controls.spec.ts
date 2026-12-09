import { expect, nativeFeature, test } from './audit-fixture';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
});

for (const width of [390, 565, 1440]) {
  test(`Legacy Work only shows a confirmed pipeline launch at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const starts: unknown[] = [];
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/v1/workflows', async route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { ok: true, workflows: [] } });
      const draft = route.request().postDataJSON();
      starts.push(draft);
      if (starts.length === 1) {
        await pending;
        return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture launch rejected.' } });
      }
      if (starts.length === 2) return route.fulfill({ json: { ok: true } });
      return route.fulfill({ status: 201, json: { ok: true, workflow: {
        run_id: 'fixture-workflow', name: draft.name, status: 'running', total_steps: 3, next_ready: ['research'],
      } } });
    });
    await page.goto('/#ai-work');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const launch = frame.getByRole('button', { name: '+ Launch YouTube Pipeline', exact: true });
    try {
      await launch.click();
      await expect.poll(() => starts.length).toBe(1);
      await expect.soft(launch).toBeDisabled({ timeout: 1200 });
    } finally {
      release();
    }
    await expect(frame.getByRole('alert')).toHaveText('Fixture launch rejected.', { timeout: 2500 });
    await launch.click();
    await expect(frame.getByRole('alert')).toHaveText('Gateway did not confirm the workflow launch.');
    await launch.click();
    await expect(frame.getByRole('heading', { name: 'YouTube Channel Production Run' })).toBeVisible();
    expect(starts).toHaveLength(3);
    for (const request of starts) expect(request).toMatchObject({
      steps: [
        { id: 'research' }, { id: 'script', depends_on: ['research'] },
        { id: 'publish', depends_on: ['script'], requires_approval: true },
      ],
    });
  });

  test(`Legacy Research validates the URL and shows fixture plan details at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const posted: unknown[] = [];
    const source = 'https://www.youtube.com/watch?v=abcdefghijk';
    await page.route('**/v1/youtube/research/plan', route => {
      posted.push(route.request().postDataJSON());
      if (posted.length === 1) return route.fulfill({ status: 503, json: { ok: false, error: 'Fixture research unavailable.' } });
      return route.fulfill({ json: { ok: true, plan: {
        phases: [{ phase: 1, name: 'Fixture research phase', steps: ['Read the fixture transcript'], heavy_model: null, estimated_ram_gb: 0 }],
      } } });
    });
    await page.goto('/#ai-research');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const url = frame.getByRole('textbox', { name: 'YouTube video or playlist URL' });
    const build = frame.getByRole('button', { name: 'Build Research Plan' });
    await expect(build).toBeDisabled();
    await url.fill('invalid URL');
    await build.click();
    expect(await url.evaluate((element: HTMLInputElement) => element.validity.typeMismatch)).toBe(true);
    expect(posted).toEqual([]);
    await url.fill(source);
    await build.click();
    await expect(frame.getByRole('alert')).toContainText('HTTP 503');
    await expect(url).toHaveValue(source);
    await build.click();
    await expect(frame.getByRole('heading', { name: 'Fixture research phase' })).toBeVisible();
    await expect(frame.getByText('Read the fixture transcript')).toBeVisible();
    expect(posted).toEqual([{ source }, { source }]);
  });

  test(`Legacy YouTube keeps draft titles until the matching episode is confirmed at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const title = 'Fixture unlisted episode';
    const written: unknown[] = [];
    await page.route('**/v1/youtube/episodes', route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { ok: true, episodes: [] } });
      written.push(route.request().postDataJSON());
      if (written.length === 1) return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture episode refused.' } });
      return route.fulfill({ status: 201, json: { ok: true, episode: {
        episode_id: 'fixture-episode', title: written.length === 2 ? 'Other episode' : title,
        stage: 'planning', owner_approved: false, assigned_role: 'producer', timeline_clips: [],
      } } });
    });
    await page.goto('/#ai-youtube');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const editor = frame.getByPlaceholder(/^New YouTube episode title/);
    const create = frame.getByRole('button', { name: '+ Create Episode', exact: true });
    await expect(create).toBeDisabled();
    await editor.fill('  ' + title + '  ');
    await create.click();
    await expect(frame.getByRole('alert')).toHaveText('Fixture episode refused.', { timeout: 2500 });
    await expect(editor).toHaveValue('  ' + title + '  ');
    await create.click();
    await expect(frame.getByRole('alert')).toHaveText('Gateway did not confirm the submitted episode.');
    await expect(editor).toHaveValue('  ' + title + '  ');
    await create.click();
    await expect(frame.getByText(title, { exact: true })).toBeVisible();
    await expect(editor).toHaveValue('');
    await expect(frame.getByText('Other episode', { exact: true })).toHaveCount(0);
    expect(written).toEqual(Array(3).fill({ title, target_duration_s: 480 }));
  });
}
