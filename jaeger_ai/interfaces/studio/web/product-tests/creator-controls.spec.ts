import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

test('Media Studio reads a real simulation result from the isolated Gateway', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  await page.goto('/#ai-studio');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const response = page.waitForResponse(result => new URL(result.url()).pathname.endsWith('/v1/workflows/dry-run'));
  await frame.getByRole('button', { name: 'Safe Dry-Run', exact: true }).click();
  expect(await (await response).json()).toMatchObject({
    ok: true,
    dry_run: { estimated_ok: true, total_steps: 4, total_side_effect_steps: 1 },
  });
  await expect(frame.getByRole('status')).toContainText('4 steps simulated, 1 side-effect step(s) safely intercepted.');
});

for (const width of [390, 565, 1440]) {
  test(`Media Studio scrubs a fixture timeline and verifies the simulation report at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const clips = [
      { id: 'intro', label: 'Fixture intro', track: 'video', startSec: 12, durationSec: 20, status: 'ready' },
      { id: 'voice', label: 'Fixture voiceover', track: 'voice', startSec: 16, durationSec: 15, status: 'needs_review' },
    ];
    await page.route('**/v1/youtube/episodes', route => route.fulfill({ json: { ok: true, episodes: [
      { episode_id: 'fixture-edit', title: 'Fixture edit', stage: 'edit', timeline_clips: clips },
    ] } }));
    const payloads: { name: string; steps: { id: string; action: string; side_effect?: boolean; read_only?: boolean }[] }[] = [];
    await page.route('**/v1/workflows/dry-run', route => {
      const body = route.request().postDataJSON();
      payloads.push(body);
      if (payloads.length === 1) return route.fulfill({ status: 503, json: { ok: false, error: 'Fixture simulator unavailable.' } });
      const report = {
        workflow_name: body.name, estimated_ok: true, total_steps: body.steps.length, total_side_effect_steps: 1,
        steps: body.steps.map((step: typeof payloads[number]['steps'][number]) => ({
          step_id: step.id, action: step.action, would_have_side_effects: step.side_effect === true,
        })),
      };
      return route.fulfill({ json: { ok: true, dry_run: payloads.length === 2 ? { ...report, total_side_effect_steps: 0 } : report } });
    });
    await page.goto('/#ai-studio');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const editor = frame.getByRole('region', { name: 'YouTube Studio Multi-Track Timeline' });
    await expect(editor).toContainText('Fixture edit');
    const report = [{ route: 'ai-studio', frame: await editor.evaluate(() => location.pathname + location.search),
      state: 'Media Studio timeline with fixture clips', controls: await inventoryControls(editor) }];
    const scrub = editor.getByRole('slider', { name: 'Scrub timeline playhead' });
    await scrub.press('End');
    await expect(editor).toContainText('Playhead 03:00 / 03:00');
    await scrub.press('ArrowLeft');
    await expect(editor).toContainText('Playhead 02:59 / 03:00');
    await scrub.press('Home');
    await expect(editor).toContainText('Playhead 00:00 / 03:00');
    for (const clip of clips) {
      await editor.getByRole('button', { name: clip.label, exact: true }).click();
      await expect(editor.locator('.jg-clip-inspector')).toContainText(clip.label);
    }
    const dryRun = editor.getByRole('button', { name: 'Safe Dry-Run', exact: true });
    await dryRun.click();
    await expect(frame.getByRole('alert')).toHaveText('Fixture simulator unavailable.');
    await dryRun.click();
    await expect(frame.getByRole('alert')).toHaveText('Gateway did not confirm the workflow simulation.');
    await dryRun.click();
    await expect(frame.getByRole('status')).toContainText('4 steps simulated, 1 side-effect step(s) safely intercepted.');
    expect(payloads).toHaveLength(3);
    expect(payloads.every(payload => payload.steps.filter(step => step.side_effect).map(step => step.action).join(',') === 'youtube_publish')).toBe(true);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Creator keeps rejected drafts and verifies project changes at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const title = 'Fixture video project';
    const project = { episode_id: 'fixture-project', title, stage: 'idea', owner_approved: false, timeline_clips: [] };
    const additions: unknown[] = [];
    const stages: unknown[] = [];
    let created = false;
    await page.route('**/v1/youtube/episodes', route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { ok: true, episodes: created ? [project] : [] } });
      additions.push(route.request().postDataJSON());
      if (additions.length === 1) return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture project could not be saved.' } });
      if (additions.length === 2) return route.fulfill({ json: { ok: true, episode: { ...project, title: 'Different fixture project' } } });
      created = true;
      return route.fulfill({ status: 201, json: { ok: true, episode: project } });
    });
    await page.route('**/v1/youtube/episodes/*/advance', route => {
      const action = route.request().postDataJSON();
      stages.push(action);
      if (stages.length === 1) return route.fulfill({ json: { ok: true, episode: { ...project, episode_id: 'another-project' } } });
      project.stage = action.stage;
      project.owner_approved = action.owner_approved === true;
      return route.fulfill({ json: { ok: true, episode: project } });
    });
    const goals: unknown[] = [];
    await page.route('**/v1/memory/goals', route => {
      const body = route.request().postDataJSON();
      goals.push(body);
      return route.fulfill({ status: 201, json: { ok: true, goal: { ...body, goal_id: 'fixture-goal' } } });
    });
    await page.route('**/v1/youtube/episodes/fixture-project/otio?fps=24', route =>
      route.fulfill({ json: { ok: true, otio: { OTIO_SCHEMA: 'Timeline.1', name: 'Fixture timeline' } } }));
    await page.route('**/v1/media/archive', route => route.fulfill({ json: { ok: true, items: [] } }));

    await page.goto('/#ai-creator');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const surface = frame.locator('.jg-workspace-page');
    const pathname = await surface.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) =>
      report.push({ route: 'ai-creator', frame: pathname, state, controls: await inventoryControls(surface) });
    const projects = frame.getByRole('button', { name: 'Projects (0)', exact: true });
    await capture('Creator before the first project');
    await frame.getByRole('button', { name: 'Outputs & Assets (0)', exact: true }).click();
    await expect(frame.getByText('No archived outputs yet')).toBeVisible();
    await projects.click();
    await expect(frame.getByText('No content projects yet')).toBeVisible();
    const add = frame.getByRole('button', { name: 'Add Project', exact: true });
    const titleInput = frame.getByPlaceholder(/^New project title/);
    const brief = frame.getByPlaceholder(/^Optional brief/);
    const channel = frame.getByRole('combobox', { name: 'Target channel' });
    await expect(add).toBeDisabled();
    await titleInput.fill(title);
    await brief.fill('Synthetic brief');
    for (const value of ['X / Social', 'Instagram', 'TikTok', 'Newsletter', 'Multi-Platform', 'YouTube', 'Newsletter']) {
      await selectAuditedOption(channel, value);
    }
    await add.click();
    const alert = frame.getByRole('alert');
    await expect(alert).toContainText('Fixture project could not be saved.');
    await expect(titleInput).toHaveValue(title);
    await add.click();
    await expect(alert).toContainText('Gateway did not confirm the new project.');
    await expect(brief).toHaveValue('Synthetic brief');
    await add.click();
    await expect(frame.getByRole('button', { name: 'Projects (1)', exact: true })).toBeVisible();
    await expect(titleInput).toHaveValue('');
    expect(additions).toEqual(Array.from({ length: 3 }, () => ({ title, topic: '[Newsletter] Synthetic brief', target_duration_s: 480 })));
    await frame.getByRole('button', { name: 'Outputs & Assets (0)', exact: true }).click();
    await expect(frame.getByText('No archived outputs yet')).toBeVisible();
    await frame.getByRole('button', { name: 'Projects (1)', exact: true }).click();

    const stage = frame.getByRole('combobox', { name: `Stage for ${title}`, exact: true });
    await expect(stage.getByRole('option', { name: 'Ready' })).toBeDisabled();
    await stage.selectOption('research');
    await expect(alert).toContainText('Gateway did not confirm the project stage.');
    await expect(stage).toHaveValue('idea');
    for (const value of ['research', 'script', 'storyboard', 'edit', 'approval_gate']) {
      await selectAuditedOption(stage, value);
    }
    await capture('Creator with a project awaiting approval');
    await frame.getByRole('button', { name: 'Track in Work', exact: true }).click();
    await expect(frame.getByRole('status')).toContainText('as an active goal');
    expect(goals).toEqual([{ domain: 'youtube', title: `Publish: ${title}`, priority: 1 }]);
    const download = page.waitForEvent('download');
    await frame.getByRole('button', { name: 'Handoff .otio', exact: true }).click();
    expect((await download).suggestedFilename()).toBe('fixture-project.otio');
    await frame.getByRole('button', { name: 'Approve to Publish', exact: true }).click();
    await expect(stage).toHaveValue('ready_to_publish');
    expect(stages).toEqual([
      ...['research', 'research', 'script', 'storyboard', 'edit', 'approval_gate'].map(stage => ({ stage })),
      { stage: 'ready_to_publish', owner_approved: true, approval_note: 'Approved in Creator Pipeline' },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
