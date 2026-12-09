import type { Page } from '@playwright/test';
import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

const wake = 'droid.wake_ritual';
const latch = 'estop.toggle';
const layout = [
  'mode.cycle', 'autonomy.cycle', 'approvals.approve_next', 'system.status', latch,
  'duplex.toggle', 'droid.eyes_cycle', wake, 'droid.live_vision_toggle', 'screen.toggle',
  'watch.toggle', 'droid.headlights_toggle', 'audio.output_toggle', 'droid.look_now', 'droid.sleep_mode',
];
const groups = [
  ['State & Autonomy', [
    ['mode.cycle', 'Droid State'], ['autonomy.cycle', 'Autonomy Score'], ['approvals.approve_next', 'Approvals Gate'],
    ['system.status', 'System Vitals'], [latch, 'E-Stop / Reset'],
  ]],
  ['Sensory Inputs', [
    ['duplex.toggle', 'Mic (Hearing)'], ['droid.eyes_cycle', 'Eyes (Cam + Gimbal)'], ['droid.live_vision_toggle', 'Vision (Gemma)'],
    ['screen.toggle', 'Screen Input'], ['watch.toggle', 'Watch-Along'],
  ]],
  ['Controls', [
    [wake, 'Jaeger Core / Wake'], ['droid.headlights_toggle', 'Desk Light'], ['audio.output_toggle', 'Audio Output'],
    ['droid.look_now', 'Look Now'], ['droid.sleep_mode', 'Sleep (Standby)'],
  ]],
  ['Extra', [
    ['voice.interrupt', 'Stop / Interrupt'], ['droid.camera_toggle', 'Camera Only'], ['droid.track_toggle', 'Gimbal Track Only'],
    ['daily.brief', 'Daily Brief'], ['webui.toggle', 'Web UI Status'], ['none', 'Blank Key'],
  ]],
] as const;
const catalog = groups.flatMap(([group, actions]) => actions.map(([id, label]) => ({ id, label, group, hint: label })));
const sample = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+6sAAAAASUVORK5CYII=', 'base64');

async function deckFixture(page: Page, width: number) {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  const settings = { awake_brightness: 90, idle_brightness: 55, quiet_brightness: 8, wallpaper_path: '/fixture/deck/first.png',
    wallpaper_mode: 'auto', standby_mode: 'photo', slideshow_interval_s: 300, wallpaper_gallery: ['/fixture/deck/first.png'], key_layout: [...layout] };
  const quiet = { start_hour: 22, end_hour: 6 };
  const requests: Record<string, unknown>[] = [];
  const uploads: Record<string, unknown>[] = [];
  const deletes: string[] = [];
  let stateReads = 0;
  let rejectWrite = false;
  let nextPoll: { wait: Promise<void>; started: () => void } | undefined;
  let snapshots = ['first.png', 'second.png'];
  const photos = () => snapshots.map(name => ({
    name, path: '/fixture/deck/' + name, url: '/deck/wallpaper-file/' + name,
    size_bytes: sample.length, active: settings.wallpaper_path.endsWith('/' + name),
    in_gallery: settings.wallpaper_gallery.includes('/fixture/deck/' + name),
  }));
  await page.route('**/api/deck/state', async route => {
    stateReads++;
    const held = nextPoll;
    nextPoll = undefined;
    const json = {
      ok: true, droid_awake: true, quiet_hours: false, estop_latched: true, quiet_window: { ...quiet },
      deck_wallpaper_mode: settings.wallpaper_mode, deck_wallpaper_visible: settings.wallpaper_mode !== 'off',
      native_deck: { hid: { connected: true }, brightness: settings.awake_brightness, settings: { ...settings }, default_key_layout: layout, available_actions: catalog },
    };
    if (held) {
      held.started();
      await held.wait;
    }
    return route.fulfill({ json, headers: held ? { 'x-audit-stale-poll': '1' } : undefined });
  });
  await page.route('**/api/deck/settings', route => {
    const body = route.request().postDataJSON();
    requests.push(body);
    if (rejectWrite) {
      rejectWrite = false;
      return route.abort('connectionrefused');
    }
    if (body.reset_key_layout) settings.key_layout = [...layout];
    if ('quiet_start_hour' in body) quiet.start_hour = body.quiet_start_hour;
    if ('quiet_end_hour' in body) quiet.end_hour = body.quiet_end_hour;
    Object.assign(settings, body);
    return route.fulfill({ json: { ok: true, native_deck: { settings } } });
  });
  await page.route('**/api/deck/wallpapers', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { wallpapers: photos() } });
    const upload = route.request().postDataJSON();
    uploads.push(upload);
    if (upload.filename === 'rejected.png') return route.fulfill({ status: 400, json: { ok: false, error: 'Fixture photo was rejected' } });
    snapshots.push(upload.filename);
    settings.wallpaper_path = '/fixture/deck/' + upload.filename;
    return route.fulfill({ json: { ok: true, wallpapers: photos() } });
  });
  await page.route('**/api/deck/wallpapers/delete', route => {
    const { name } = route.request().postDataJSON();
    deletes.push(name);
    snapshots = snapshots.filter(candidate => candidate !== name);
    if (settings.wallpaper_path.endsWith('/' + name)) settings.wallpaper_path = snapshots.length ? '/fixture/deck/' + snapshots[0] : '';
    settings.wallpaper_gallery = settings.wallpaper_gallery.filter(path => !path.endsWith('/' + name));
    return route.fulfill({ json: { ok: true, wallpapers: photos() } });
  });
  await page.route('**/api/deck/wallpaper-file/*', route => route.fulfill({ body: sample, contentType: 'image/png' }));
  let hardwareActions = 0;
  await page.route('**/api/deck/action', route => {
    hardwareActions++;
    return route.abort();
  });
  await page.goto('/#stream-deck');
  const view = page.locator('.settings-page');
  await expect(view.getByText('USB HID Owned', { exact: true })).toBeVisible();
  const holdPoll = () => {
    let release!: () => void;
    let started!: () => void;
    const wait = new Promise<void>(resolve => { release = resolve; });
    const startedWaiting = new Promise<void>(resolve => { started = resolve; });
    nextPoll = { wait, started };
    return { release, started: startedWaiting };
  };
  return { view, settings, quiet, requests, uploads, deletes, holdPoll, hardwareActions: () => hardwareActions,
    reads: () => stateReads, rejectNext: () => { rejectWrite = true; } };
}

for (const width of [390, 565, 1440]) {
  test(`Stream Deck saves all brightness controls and keeps quiet-hour drafts across polls at ${width}px`, async ({ page }) => {
    const fixture = await deckFixture(page, width);
    for (const [label, field, keyboard, expected] of [
      ['Awake Cockpit Brightness', 'awake_brightness', 'ArrowLeft', 89],
      ['Daytime Standby Brightness', 'idle_brightness', 'End', 100],
      ['Night / Quiet-Hours Brightness', 'quiet_brightness', 'Home', 0],
    ] as const) {
      const slider = fixture.view.getByRole('slider', { name: label, exact: true });
      await expect(slider).toBeEnabled();
      await slider.press(keyboard);
      await expect.poll(() => fixture.settings[field], { timeout: 2000 }).toBe(expected);
      await expect(slider).toHaveValue(String(expected));
    }
    const awake = fixture.view.getByRole('slider', { name: 'Awake Cockpit Brightness', exact: true });
    await expect(awake).toBeEnabled();
    const size = await awake.boundingBox();
    if (!size) throw new Error('Brightness slider must be visible');
    await awake.click({ position: { x: size.width - 3, y: size.height / 2 } });
    await expect.poll(() => fixture.settings.awake_brightness).toBeGreaterThan(89);
    const pointerBrightness = fixture.settings.awake_brightness;
    const start = fixture.view.getByLabel('Quiet starts');
    const end = fixture.view.getByLabel('Quiet ends', { exact: true });
    await selectAuditedOption(start, '19');
    await selectAuditedOption(end, '7');
    const previousRead = fixture.reads();
    await expect.poll(fixture.reads, { timeout: 8000 }).toBeGreaterThan(previousRead);
    await expect(start).toHaveValue('19');
    await expect(end).toHaveValue('7');
    fixture.rejectNext();
    const save = fixture.view.getByRole('button', { name: 'Save Quiet Hours' });
    await save.click();
    await expect(fixture.view.getByRole('status')).toContainText('Could not update Stream Deck settings');
    await expect(start).toHaveValue('19');
    await expect(end).toHaveValue('7');
    const poll = fixture.holdPoll();
    try {
      await poll.started;
      await save.click();
      await expect(fixture.view.getByRole('status')).toContainText('Quiet hours saved (19:00–07:00).');
      const stale = page.waitForResponse(response => response.headers()['x-audit-stale-poll'] === '1');
      poll.release();
      await (await stale).finished();
      await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
      expect(await start.inputValue()).toBe('19');
      expect(await end.inputValue()).toBe('7');
    } finally {
      poll.release();
    }
    expect(fixture.quiet).toEqual({ start_hour: 19, end_hour: 7 });
    expect(fixture.requests).toHaveLength(6);
    await page.reload();
    await expect(start).toHaveValue('19');
    await expect(awake).toHaveValue(String(pointerBrightness));
  });
}

for (const width of [390, 565, 1440]) {
  test(`Stream Deck exercises all 15 key slots, previews and the local photo workflow at ${width}px`, async ({ page }, info) => {
    const fixture = await deckFixture(page, width);
    const { view, settings, requests, uploads, deletes } = fixture;
    const button = (name: string) => view.getByRole('button', { name, exact: true });
    const reports = [{ route: 'stream-deck', frame: '/', state: 'deck: Awake factory layout', controls: await inventoryControls(view) }];
    const key = (index: number, id: string) => button(`Key ${index + 1}: ${catalog.find(item => item.id === id)?.label}`);
    for (let i = 0; i < 15; i++) {
      await key(i, layout[i]).press('Enter');
      await expect(view.getByText(`Assign Key #${i + 1}`, { exact: true })).toBeVisible();
      if (i === 4 || i === 7) {
        await button('Close').click();
        await expect(view.getByText(`Assign Key #${i + 1}`, { exact: true })).toBeHidden();
        await key(i, layout[i]).press('Enter');
      }
      await button('Daily Brief').click();
      await expect(key(i, 'daily.brief')).toBeEnabled();
    }
    expect(settings.key_layout.filter(action => action === 'daily.brief')).toHaveLength(15);
    await button('Reset Default').click();
    await expect(key(0, layout[0])).toBeVisible();
    expect(requests.filter(request => request.key_layout)).toHaveLength(15);
    expect(requests.at(-1)).toEqual({ reset_key_layout: true });

    let currentAction = layout[0];
    for (const { id, label } of catalog) {
      await key(0, currentAction).click();
      if (id === catalog[0].id) {
        reports.push({ route: 'stream-deck', frame: '/', state: 'deck: Key action catalogue', controls: await inventoryControls(view) });
      }
      await button(label).click();
      await expect(view.getByText('Assign Key #1', { exact: true })).toBeHidden();
      await expect(key(0, id)).toBeEnabled();
      currentAction = id;
    }
    await button('Standby Preview').click();
    await expect(view.getByTitle('Key 8: droid.wake_ritual')).toContainText('WAKE');
    await expect(view.getByTitle('Key 5: estop.toggle')).toContainText('LATCHED');
    await expect(button('Key 2: Inactive in standby')).toBeDisabled();
    reports.push({ route: 'stream-deck', frame: '/', state: 'deck: Standby with Emergency Stop latched', controls: await inventoryControls(view) });
    const preview = view.getByRole('img', { name: 'Standby wallpaper preview' });
    await expect(preview).toBeVisible();
    for (const [label, visible] of [['Always Dark', false], ['Auto (Off at Night)', true], ['Always Show', true]] as const) {
      await button(label).click();
      await expect(preview).toBeVisible({ visible });
    }
    await button('Stealth Black').click();
    await expect(preview).toBeHidden();
    await button('Photo Slideshow').click();
    const interval = view.getByRole('combobox', { name: 'Slideshow interval' });
    for (const value of ['30', '120', '300', '900', '1800', '3600']) await selectAuditedOption(interval, value);
    await expect.poll(() => settings.slideshow_interval_s).toBe(3600);
    const gallery = (name: string) => view.getByRole('checkbox', { name: `Include ${name} in slideshow`, exact: true });
    await gallery('first.png').click();
    await expect(gallery('first.png')).not.toBeChecked();
    await gallery('first.png').click();
    await expect(gallery('first.png')).toBeChecked();
    await gallery('second.png').click();
    await expect.poll(() => settings.wallpaper_gallery).toContain('/fixture/deck/second.png');
    await expect(gallery('second.png')).toBeChecked();
    await button('Use second.png now').click();
    await expect(preview).toHaveAttribute('src', /second\.png$/);
    await gallery('second.png').click();
    await expect.poll(() => settings.wallpaper_gallery).not.toContain('/fixture/deck/second.png');
    await expect(gallery('second.png')).not.toBeChecked();
    await button('Use first.png now').click();
    await expect(preview).toHaveAttribute('src', /first\.png$/);
    await button('Single Photo').click();
    await expect(interval).toBeHidden();

    const choosePhoto = async (name: string) => {
      const picker = page.waitForEvent('filechooser');
      await button('+ Upload Photo(s)').click();
      await (await picker).setFiles({ name, mimeType: 'image/png', buffer: sample });
    };
    await choosePhoto('rejected.png');
    await expect(view.getByRole('status')).toContainText('Fixture photo was rejected');
    await expect(view.getByRole('img', { name: 'rejected.png', exact: true })).toBeHidden();
    await choosePhoto('saved.png');
    await expect(view.getByRole('status')).toContainText('Photo saved locally');
    await expect(preview).toHaveAttribute('src', /saved\.png$/);
    expect(uploads.map(upload => upload.filename)).toEqual(['rejected.png', 'saved.png']);
    for (const name of ['saved.png', 'second.png', 'first.png']) {
      await button(`Remove ${name}`).click();
      await expect(view.getByRole('img', { name, exact: true })).toBeHidden();
    }
    await expect(preview).toBeHidden();
    expect(deletes).toEqual(['saved.png', 'second.png', 'first.png']);
    await button('Awake Cockpit').click();
    await expect(key(1, layout[1])).toBeEnabled();
    expect(fixture.hardwareActions()).toBe(0);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report: reports }), contentType: 'application/json' });
    await view.getByRole('link', { name: /^Open Droid Console/ }).click();
    await expect(page).toHaveURL(/#droid$/);
  });
}
