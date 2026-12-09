import type { Page } from '@playwright/test';
import { expect, selectAuditedOption, test } from './audit-fixture';

type Write = { path: string; body: Record<string, unknown> };
async function stageFixture(page: Page, width: number, delays?: { validation?: Promise<void>; submission?: Promise<void> }, route = 'config-perform') {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  const baseState = await (await page.request.get('/api/state')).json();
  const files = new Map([['scenes/welcome.scene', 'say Fixture introduction.\n']]);
  const writes: Write[] = [];
  let playing = false;
  let waiting = false;
  let voice = true;
  let conflict = false;
  await page.route('**/api/state', route => route.fulfill({ json: { ...baseState, ready: true, status: playing ? 'Rehearsing' : 'Ready', voice,
    scene: { waiting, expect: 'Fixture reply' } } }));
  await page.route('**/api/avatar', route => route.fulfill({ json: { url: '', error: '', status: '', catalog: [] } }));
  await page.route('**/v1/system/modules', route => route.fulfill({ json: { modules: {} } }));
  await page.route('**/texts', route => route.fulfill({ json: [...files.keys()].map(path => ({ path, kind: 'scene' })) }));
  await page.route('**/texts/file*', route => {
    const request = route.request();
    if (request.method() === 'GET') {
      const path = new URL(request.url()).searchParams.get('path')!;
      return route.fulfill({ json: { text: files.get(path) } });
    }
    const body = request.postDataJSON();
    writes.push({ path: '/texts/file', body });
    if (conflict && body.create_only) return route.fulfill({ status: 409, json: { error: 'Scene already exists.' } });
    files.set(body.path, body.text);
    return route.fulfill({ json: { ok: true, path: body.path, kind: 'scene' } });
  });
  await page.route('**/api/scenes/check', async route => {
    const body = route.request().postDataJSON();
    writes.push({ path: '/api/scenes/check', body });
    await delays?.validation;
    if (String(body.script).includes('invalid')) return route.fulfill({ status: 400, json: { error: 'Fixture rejected invalid cue' } });
    await route.fulfill({ json: { beats: [{ say: 'Fixture dialogue', cues: [{ emotion: 'joy' }] }, { listen: '' }, { wait: 1 }] } });
  });
  await page.route(url => url.pathname === '/perform', async route => {
    const body = route.request().postDataJSON();
    writes.push({ path: '/perform', body });
    await delays?.submission;
    playing = true;
    waiting = true;
    await route.fulfill({ json: { ok: true, request_id: 'fixture-rehearsal' } });
  });
  await page.route('**/api/scenes/cue', route => {
    writes.push({ path: '/api/scenes/cue', body: route.request().postDataJSON() });
    waiting = false;
    return route.fulfill({ json: { ok: true, request_id: 'fixture-cue' } });
  });
  await page.route('**/api/stop', route => {
    writes.push({ path: '/api/stop', body: route.request().postDataJSON() });
    playing = false;
    waiting = false;
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto(`/#${route}`);
  return { stage: page.locator('.stage-page'), files, writes, playing: () => playing, setVoice: (value: boolean) => { voice = value; },
    createConflict: () => { conflict = true; } };
}

for (const route of ['perform', 'config-perform']) for (const width of [390, 565, 1440]) {
  test(`Stage & Cues edits, validates, saves and rehearses a fixture scene on ${route} at ${width}px`, async ({ page }) => {
    const { stage, files, writes, setVoice, createConflict } = await stageFixture(page, width, undefined, route);
    const button = (name: string) => stage.getByRole('button', { name, exact: true });
    const script = stage.getByRole('textbox', { name: 'Scene steps' });
    const filename = stage.getByRole('textbox', { name: 'Scene name' });
    const saved = stage.getByRole('combobox', { name: 'Saved scene' });
    const status = (name: string) => stage.getByRole('status').filter({ hasText: name });
    await expect(button('Play scene')).toBeEnabled();
    await expect(button('Add cue')).toBeDisabled();
    await expect(button('Save scene')).toBeDisabled();

    page.once('dialog', dialog => dialog.dismiss());
    await saved.selectOption('scenes/welcome.scene');
    await expect(script).not.toHaveValue(files.get('scenes/welcome.scene')!);
    page.once('dialog', dialog => dialog.accept());
    await saved.selectOption('scenes/welcome.scene');
    await expect(script).toHaveValue(files.get('scenes/welcome.scene')!);
    await expect(filename).toHaveValue('welcome');
    await expect(saved).toHaveValue('');
    await saved.evaluate(element => element.dispatchEvent(new Event('studio-audit:verified-selection', { bubbles: true })));
    const cueType = stage.getByRole('combobox', { name: 'Cue type' });
    const value = stage.getByRole('textbox', { name: 'Cue value' });
    for (const [command, argument] of [
      ['say', 'Hello fixture'], ['wait', '1'], ['hold', '1'], ['emotion', 'joy'], ['action', 'wave'],
      ['look', 'center'], ['on', 'Hello action wave'], ['listen', ''],
    ]) {
      await selectAuditedOption(cueType, command);
      await value.fill(argument);
      await button('Add cue').click();
      await expect(script).toHaveValue(new RegExp(`\\n${command}${argument ? ' ' + argument : ''}\\n$`));
    }
    await stage.locator('summary').filter({ hasText: 'Scene commands' }).press('Enter');
    await expect(stage.getByText('Motion sequences and bitmap assets', { exact: false })).toBeVisible();
    await button('Validate cues').click();
    await expect(status('3 cues checked')).toBeVisible();
    await expect(stage.getByText('emotion: joy', { exact: true })).toBeVisible();
    await expect(stage.getByText('Human cue', { exact: true })).toBeVisible();
    const editable = await script.inputValue();
    await script.fill(editable + '\ninvalid');
    await expect(stage.getByRole('heading', { name: /needs revalidation/ })).toBeVisible();
    await button('Validate cues').click();
    await expect(stage.getByRole('alert')).toHaveText('Fixture rejected invalid cue');
    await script.fill(editable);
    await filename.fill('fixture new');
    await button('Save scene').click();
    await expect(status('Scene saved.')).toBeVisible();
    expect(files.get('scenes/fixture new.scene')).toBe(editable);
    expect(writes.find(op => op.path === '/texts/file')?.body.create_only).toBe(true);

    await filename.fill('welcome');
    page.once('dialog', dialog => dialog.dismiss());
    await button('Save scene').click();
    expect(files.get('scenes/welcome.scene')).toBe('say Fixture introduction.\n');
    page.once('dialog', dialog => dialog.accept());
    await button('Save scene').click();
    await expect(status('Scene saved.')).toBeVisible();
    expect(files.get('scenes/welcome.scene')).toBe(editable);
    createConflict();
    await filename.fill('fixture collision');
    await button('Save scene').click();
    await expect(stage.getByRole('alert')).toHaveText('Scene already exists.');
    await expect(script).toHaveValue(editable);

    await button('Play scene').click();
    await expect(status('Performance queued.')).toBeVisible();
    await expect(status('Waiting for a human cue')).toBeVisible();
    await expect(button('Play scene')).toBeDisabled();
    await stage.getByRole('textbox', { name: 'Human cue' }).fill('Synthetic cue');
    await button('Continue scene').click();
    await expect(stage.getByRole('textbox', { name: 'Human cue' })).toBeHidden();
    expect(writes.find(op => op.path === '/api/scenes/cue')?.body).toEqual({ text: 'Synthetic cue' });
    await button('Stop').click();
    await expect(status('Playback stopped.')).toBeVisible();
    setVoice(false);
    await expect(button('Play scene')).toBeDisabled();
    await stage.getByRole('link', { name: 'Voice settings', exact: true }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'voice');
    await page.goBack();
    await expect(script).toHaveValue(editable);
    await script.fill('');
    await page.reload();
    await expect(script).toHaveValue('');
    await button('Scene library').click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'scenes');
  });
}

for (const kind of ['validation', 'submission'] as const) {
  test(`Stage Stop stays available during pending ${kind} and leaves playback stopped`, async ({ page }) => {
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    const { stage, writes, playing } = await stageFixture(page, 565, { [kind]: held });
    const play = stage.getByRole('button', { name: 'Play scene' });
    const stop = stage.getByRole('button', { name: 'Stop', exact: true });
    const stops = () => writes.filter(op => op.path === '/api/stop').length;
    try {
      await play.click();
      await expect.poll(() => writes.some(op => op.path === (kind === 'validation' ? '/api/scenes/check' : '/perform'))).toBe(true);
      await expect(stop).toBeEnabled({ timeout: 1500 });
      await stop.click();
      await expect.poll(stops).toBe(1);
      if (kind === 'submission') await expect(play).toBeDisabled();
    } finally {
      release();
    }
    await expect(stage.getByRole('status').filter({ hasText: 'Playback stopped.' })).toBeVisible();
    await expect(play).toBeEnabled();
    expect(stops()).toBe(kind === 'submission' ? 2 : 1);
    expect(writes.filter(op => op.path === '/perform')).toHaveLength(kind === 'submission' ? 1 : 0);
    expect(playing()).toBe(false);
  });
}

test('Stage Save refuses to replace a scene created by another tab after the list loaded', async ({ page, context }) => {
  const second = await context.newPage();
  const filename = 'stage_same_fixture';
  const path = `scenes/${filename}.scene`;
  const firstScript = 'say First stage draft.\n';
  const secondScript = 'say Second stage draft.\n';
  for (const [tab, text] of [[page, firstScript], [second, secondScript]] as const) {
    const listed = tab.waitForResponse(response => new URL(response.url()).pathname === '/texts' && response.request().method() === 'GET');
    await tab.goto('/#config-perform');
    expect((await listed).ok()).toBe(true);
    await tab.getByRole('textbox', { name: 'Scene steps' }).fill(text);
    await tab.getByRole('textbox', { name: 'Scene name' }).fill(filename);
  }
  await page.getByRole('button', { name: 'Save scene' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Scene saved.' })).toBeVisible();
  const refused = second.waitForResponse(response => response.url().endsWith('/texts/file') && response.request().method() === 'POST');
  await second.getByRole('button', { name: 'Save scene' }).click();
  expect((await refused).status()).toBe(409);
  await expect(second.getByRole('alert')).toContainText('already exists');
  await expect(second.getByRole('textbox', { name: 'Scene steps' })).toHaveValue(secondScript);
  const actual = await page.request.get(`/texts/file?path=${encodeURIComponent(path)}`);
  expect((await actual.json()).text).toBe(firstScript);
});
