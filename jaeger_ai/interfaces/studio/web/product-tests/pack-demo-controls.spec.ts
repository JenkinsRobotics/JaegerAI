import type { Page } from '@playwright/test';
import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

const packs = ['fixture-stage', 'fixture-other'].map(pack => ({
  pack, name: pack === 'fixture-stage' ? 'Fixture Stage' : 'Fixture Other', author: 'Fixture author',
  version: '1.0', description: 'Synthetic avatar pack', license: 'Fixture license', card: false,
}));
const looks = [
  ['fixture-stage', 'main_2d'], ['fixture-stage', 'alternate_3d'],
  ['fixture-stage', 'broken_2d'], ['fixture-other', 'other_2d'],
].map(([pack, key]) => ({ pack, key, name: key, format: 'fixture', adapter: 'fixture',
  playable: key !== 'broken_2d', body: key !== 'broken_2d', reason: 'Fixture cannot render this look.' }));
const offers = { emotions: ['happy'], reactions: ['blink'], actions: ['wave'], clips: { demo_clip: {} } };
const files = [
  { path: 'docs/readme.txt', kind: 'text', bytes: 20 },
  { path: 'docs/unavailable.txt', kind: 'text', bytes: 30 },
  { path: 'art/poster.png', kind: 'picture', bytes: 100 },
  { path: 'media/tone.wav', kind: 'sound', bytes: 100 },
  { path: 'media/sample.webm', kind: 'video', bytes: 100 },
  { path: 'models/fixture.vrm', kind: 'model', bytes: 2000 },
];
const sample = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+6sAAAAASUVORK5CYII=', 'base64');
const videoFrame = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAILEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHWTbuMU6uEElTDZ1OsggEyTbuMU6uEHFO7a1OsggH17AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxMYXZmNjMuMS4xMDJXQYxMYXZmNjMuMS4xMDJEiYhAj0AAAAAAABZUrmvXrgEAAAAAAABO14EBc8WIKEfg0zyNMcecgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QdzWUA4JCwgRC6gRCagQJVsIRVuYEBVe6BAOwBAAAAAAAAAgAAElTDZ/pzc59jwIBnyJlFo4dFTkNPREVSRIeMTGF2ZjYzLjEuMTAyc3PVY8CLY8WIKEfg0zyNMcdnyKBFo4dFTkNPREVSRIeTTGF2YzYzLjEuMTAyIGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDEuMDAwMDAwMDAwAB9DtnW/54EAo6OBAACAEAIAnQEqEAAQAABHCIWFiIWEiAICAAwNYAD+/6tQgKOVgQH0ALEBAAUQrAAYABhYL/QACAAAHFO7a5G7j7OBALeK94EB8YIBsfCBAw==', 'base64');
const silentAudio = Buffer.alloc(44 + 8000);
// One second of silent 8-bit PCM.
silentAudio.write('RIFF', 0);
silentAudio.writeUInt32LE(silentAudio.length - 8, 4);
silentAudio.write('WAVEfmt ', 8);
silentAudio.writeUInt32LE(16, 16);
silentAudio.writeUInt16LE(1, 20);
silentAudio.writeUInt16LE(1, 22);
silentAudio.writeUInt32LE(8000, 24);
silentAudio.writeUInt32LE(8000, 28);
silentAudio.writeUInt16LE(1, 32);
silentAudio.writeUInt16LE(8, 34);
silentAudio.write('data', 36);
silentAudio.writeUInt32LE(8000, 40);
silentAudio.fill(128, 44);

async function setupDemo(page: Page, width: number, delays?: { opening?: Promise<void>; reaction?: Promise<void> }, route = 'config-demo') {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  const starts: { id: string; look: string; size: number }[] = [];
  const closed: string[] = [];
  const openedWindows: string[] = [];
  const commands: { id: string; op: string; value?: unknown }[] = [];
  const live = new Map<string, object>();
  await page.route(url => url.pathname === '/packs', route => route.fulfill({ json: packs }));
  await page.route(url => url.pathname === '/looks', route => route.fulfill({ json: looks }));
  await page.route(url => url.pathname === '/players', async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [...live.values()] });
    const { look, size, fps } = route.request().postDataJSON();
    const id = 'fixture-' + (starts.length + 1);
    starts.push({ id, look, size });
    if (id === 'fixture-1') await delays?.opening;
    const player = { id, look, size, fps, viewer: '/fixture-stage-player/' + id, status: 'Fixture on stage', offers };
    live.set(id, player);
    await route.fulfill({ json: player });
  });
  await page.route('**/players/*/{close,control,popout}', async route => {
    const [, , id, action] = new URL(route.request().url()).pathname.split('/');
    if (action === 'close') {
      closed.push(id);
      live.delete(id);
    } else if (action === 'popout') {
      openedWindows.push(id);
      return route.fulfill({ json: { native: true } });
    } else {
      const body = route.request().postDataJSON();
      commands.push({ id, ...body });
      if (body.op === 'reaction' && delays?.reaction) {
        await delays.reaction;
        return route.fulfill({ status: 409, json: { ok: false, error: 'Old fixture reaction failed' } });
      }
    }
    await route.fulfill({ json: { ok: true } });
  });
  await page.route('**/fixture-stage-player/*', route => route.fulfill({ body: '<p>Synthetic stage renderer</p>', contentType: 'text/html' }));
  await page.route('**/packs/*/files', route => route.fulfill({ json: files }));
  await page.route('**/packs/*/file?*', route => {
    const path = new URL(route.request().url()).searchParams.get('path') || '';
    if (path.endsWith('readme.txt')) return route.fulfill({ contentType: 'text/plain', body: 'Synthetic pack asset' });
    if (path.endsWith('poster.png')) return route.fulfill({ contentType: 'image/png', body: sample });
    if (path.endsWith('tone.wav')) return route.fulfill({ contentType: 'audio/wav', body: silentAudio });
    if (path.endsWith('sample.webm')) return route.fulfill({ contentType: 'video/webm', body: videoFrame });
    return route.fulfill({ status: 404, body: 'Fixture asset unavailable' });
  });
  await page.goto(`/#${route}`);
  await page.bringToFront();
  return { demo: page.locator('.demo'), starts, closed, commands, openedWindows, live };
}

for (const route of ['config-demo', 'demo']) for (const width of [390, 565, 1440]) {
  const surface = route === 'demo' ? ' on demo' : '';
  test(`Pack Demo exercises stage controls, tabs, and asset filters${surface} at ${width}px`, async ({ page }, info) => {
    const { demo, starts, closed, commands, openedWindows } = await setupDemo(page, width, undefined, route);
    const tab = (name: string) => demo.getByRole('tab', { name, exact: true });
    const button = (name: string) => demo.getByRole('button', { name, exact: true });
    const stage = demo.locator('iframe');
    await expect(stage).toHaveAttribute('title', 'fixture-stage/main_2d on the demo stage');
    await expect(demo.frameLocator('iframe').getByText('Synthetic stage renderer')).toBeVisible();
    const report = [{ route, frame: '/', state: 'Pack Demo fixture on stage', controls: await inventoryControls(demo) }];
    const animate = demo.getByRole('tabpanel', { name: 'Animate' });
    for (const name of ['happy', 'blink', 'wave', 'demo clip']) await animate.getByRole('button', { name, exact: true }).click();
    await animate.getByRole('checkbox', { name: 'Speaking' }).check();
    const jaw = animate.getByRole('slider', { name: /^Jaw/ });
    await jaw.press('End');
    const gaze = animate.getByLabel('Preview gaze');
    await gaze.press('ArrowRight');
    await expect.poll(() => commands.some(command => command.op === 'gaze' && Array.isArray(command.value) && command.value[0] > 0)).toBe(true);
    await gaze.hover({ position: { x: 5, y: 5 } });
    await expect.poll(() => commands.some(command => command.op === 'gaze' && Array.isArray(command.value) &&
      command.value[0] < 0 && command.value[1] < 0)).toBe(true);
    await button('Pop out').click();
    await expect.poll(() => openedWindows).toEqual(['fixture-1']);

    await tab('Animate').press('ArrowRight');
    await expect(tab('Assets')).toBeFocused({ timeout: 1500 });
    await expect(demo.getByRole('tabpanel', { name: 'Assets' })).toBeVisible();
    const filters = demo.getByRole('group', { name: 'Kind of file' });
    await expect(filters.getByRole('button', { name: 'All', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await filters.getByRole('button', { name: 'Text', exact: true }).click();
    await button('readme.txt').click();
    await expect(demo.getByText('Synthetic pack asset')).toBeVisible();
    await button('unavailable.txt').click();
    await expect(demo.getByText('Could not be read.')).toBeVisible();
    await filters.getByRole('button', { name: 'Pictures', exact: true }).click();
    await button('poster.png').click();
    await expect(demo.getByRole('img', { name: 'art/poster.png' })).toBeVisible();
    await filters.getByRole('button', { name: 'Sounds', exact: true }).click();
    await button('tone.wav').click();
    const audio = demo.locator('audio[controls]');
    await expect(audio).toHaveAttribute('src', /tone\.wav$/);
    expect(await audio.evaluate(async (media: HTMLMediaElement) => {
      await media.play();
      const playing = !media.paused;
      media.pause();
      return playing;
    })).toBe(true);
    await filters.getByRole('button', { name: 'Videos', exact: true }).click();
    await button('sample.webm').click();
    const video = demo.locator('video[controls]');
    await expect(video).toHaveAttribute('src', /sample\.webm$/);
    expect(await video.evaluate(async (media: HTMLMediaElement) => {
      await media.play();
      const playing = !media.paused;
      media.pause();
      return playing;
    })).toBe(true);
    await filters.getByRole('button', { name: 'Models', exact: true }).click();
    await expect(demo.getByText('fixture.vrm')).toBeVisible();
    await expect(button('fixture.vrm')).toBeHidden();
    await filters.getByRole('button', { name: 'All', exact: true }).click();
    const folder = demo.getByText(/^docs 2$/).filter({ visible: true });
    await folder.click();
    await expect(button('readme.txt')).toBeHidden();
    await folder.click();
    await expect(button('readme.txt')).toBeVisible();

    await tab('Assets').press('Home');
    await expect(tab('Animate')).toBeFocused();
    await expect(animate.getByRole('button', { name: 'happy' })).toHaveAttribute('aria-pressed', 'true');
    await expect(animate.getByRole('checkbox', { name: 'Speaking' })).toBeChecked();
    await expect(jaw).toHaveValue('1');
    await button('Stop everything').click();
    await expect(jaw).toHaveValue('0');
    await expect(animate.getByRole('checkbox', { name: 'Speaking' })).not.toBeChecked();
    await tab('Animate').press('End');
    await expect(tab('Looks')).toBeFocused();
    await expect(demo.getByText('Fixture cannot render this look.')).toBeVisible();
    await expect(button('On stage')).toBeDisabled();
    await button('Show').click();
    await expect(stage).toHaveAttribute('title', 'fixture-stage/alternate_3d on the demo stage');
    await expect.poll(() => closed).toContain('fixture-1');

    const size = demo.getByRole('combobox', { name: /^Size/ });
    for (const value of ['128', '256', '512']) {
      await selectAuditedOption(size, value);
      await expect.poll(() => starts.at(-1)?.size).toBe(Number(value));
    }
    await selectAuditedOption(demo.getByRole('combobox', { name: /^Pack/ }), 'fixture-other');
    await expect(stage).toHaveAttribute('title', 'fixture-other/other_2d on the demo stage');
    await selectAuditedOption(demo.getByRole('combobox', { name: /^Pack/ }), 'fixture-stage');
    await selectAuditedOption(demo.getByRole('combobox', { name: /^Look/ }), 'main_2d');
    await expect(stage).toHaveAttribute('title', 'fixture-stage/main_2d on the demo stage');
    for (const name of ['Assets', 'Animate', 'Looks']) {
      await tab(name).click();
      await expect(tab(name)).toHaveAttribute('aria-selected', 'true');
      await expect(demo.getByRole('tabpanel', { name })).toBeVisible();
    }
    expect(commands.filter(command => command.op !== 'gaze')).toEqual([
      { id: 'fixture-1', op: 'emotion', value: 'happy' },
      { id: 'fixture-1', op: 'reaction', value: 'blink' },
      { id: 'fixture-1', op: 'act', value: 'wave' },
      { id: 'fixture-1', op: 'clip', value: 'demo_clip' },
      { id: 'fixture-1', op: 'speaking', value: true },
      { id: 'fixture-1', op: 'jaw', value: 1 },
      { id: 'fixture-1', op: 'stop' },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('Pack Demo closes superseded players and ignores an old stage command failure', async ({ page }) => {
  let finishOpen!: () => void;
  let finishReaction!: () => void;
  const opening = new Promise<void>(resolve => { finishOpen = resolve; });
  const reaction = new Promise<void>(resolve => { finishReaction = resolve; });
  const { demo, starts, closed, commands, live } = await setupDemo(page, 565, { opening, reaction });
  const stage = demo.locator('iframe');
  try {
    await expect.poll(() => starts.length).toBe(1);
    await selectAuditedOption(demo.getByRole('combobox', { name: /^Look/ }), 'alternate_3d');
    await expect(stage).toHaveAttribute('title', 'fixture-stage/alternate_3d on the demo stage');
    finishOpen();
    await expect.poll(() => closed).toContain('fixture-1');
    await expect(stage).toHaveAttribute('title', 'fixture-stage/alternate_3d on the demo stage');

    await demo.getByRole('button', { name: 'blink' }).click();
    await expect.poll(() => commands.some(command => command.id === 'fixture-2' && command.op === 'reaction')).toBe(true);
    await selectAuditedOption(demo.getByRole('combobox', { name: /^Look/ }), 'main_2d');
    await expect(stage).toHaveAttribute('title', 'fixture-stage/main_2d on the demo stage');
    const failed = page.waitForResponse(response => response.url().endsWith('/players/fixture-2/control'));
    finishReaction();
    expect((await failed).status()).toBe(409);
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    await expect(demo.locator('.demo-status')).toHaveText('Fixture on stage');
    await page.goto('/#chat');
    await expect.poll(() => live.size).toBe(0);
  } finally {
    finishOpen();
    finishReaction();
  }
});
