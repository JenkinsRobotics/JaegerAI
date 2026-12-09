import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) test(`Droid controls send the expected requests to simulated hardware at ${width}px`, async ({ page }) => {
  await page.setViewportSize({ width, height: 900 });
  let awake = false;
  let latched = false;
  let armed = false;
  let deviceOffline = false;
  const browserErrors: string[] = [];
  page.on('pageerror', error => browserErrors.push(error.message));
  const controls = /\/(?:v1\/(?:droid\/|watch\/|safety(?:\/|$)|system\/(?:modules|estop)|identity\/calibration)|api\/deck\/)/;
  await page.route(controls, async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET') {
      const fixtures: Record<string, object> = {
        '/v1/droid/status': { awake, estop_latched: latched },
        '/v1/safety': { armed, estop_engaged: latched },
        '/v1/identity/calibration': { owner_name: 'Audit operator' },
        '/v1/system/modules': { modules: { demo: { id: 'demo', label: 'Demo input', enabled: false } }, presets: [{ id: 'privacy', label: 'Privacy mode' }] },
        '/api/deck/state': { autonomy: { level: 1 }, approvals: { pending_count: 2 } },
      };
      return route.fulfill({ json: fixtures[path] ?? {} });
    }
    if (deviceOffline) return route.abort('connectionrefused');
    if (path === '/v1/droid/act') {
      const { action } = request.postDataJSON();
      if (action === 'camera_on' || action === 'camera_off') awake = action === 'camera_on';
    }
    if (path === '/v1/system/estop') {
      latched = request.postDataJSON().active;
      armed = false;
    }
    if (path === '/v1/safety/arm' || path === '/v1/safety/disarm') armed = path.endsWith('/arm') && !latched;
    return route.fulfill({ json: { ok: true, observation: 'Simulated camera result', summary: 'Simulated room scan' } });
  });
  const click = async (name: string | RegExp, path: string, body: object) => {
    await test.step(String(name), async () => {
      const [request] = await Promise.all([
        page.waitForRequest(request => request.method() === 'POST' && new URL(request.url()).pathname === path, { timeout: 5000 }),
        page.getByRole('button', { name, exact: typeof name === 'string' }).click({ timeout: 5000 }),
      ]);
      expect(request.postDataJSON()).toMatchObject(body);
    });
  };
  await page.goto('/#droid');
  await click('Wake Camera', '/v1/droid/act', { action: 'camera_on' });
  await click(/^Privacy Park/, '/v1/droid/act', { action: 'camera_off' });
  await click('What Am I Holding?', '/v1/droid/look', { question: expect.any(String) });
  await expect(page.getByText(/Simulated camera result/)).toBeVisible();
  for (const [name, body] of [
    ['← Left', { action: 'look_at', pan_delta: -25 }], ['Center', { action: 'center' }],
    ['Right →', { action: 'look_at', pan_delta: 25 }], ['Track Me', { action: 'track_person', enabled: true }],
  ] as const) {
    await click(name, '/v1/droid/act', body);
  }
  await click('Scan Surroundings', '/v1/droid/act', { action: 'look_around' });
  await click('Identify People', '/v1/droid/people/scan', { center_on_primary: true });
  await expect(page.getByText('Simulated room scan')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Remember Face' })).toBeDisabled();
  await page.getByRole('textbox', { name: 'Name to remember' }).fill('Audit person');
  await selectAuditedOption(page.getByRole('combobox', { name: 'Role', exact: true }), 'guest');
  await click('Remember Face', '/v1/droid/people/enroll', { name: 'Audit person', role: 'guest', enroll_camera: true });
  await expect(page.getByText('Remembered Audit person')).toBeVisible();

  for (const [name, action, args] of [
    ['L1 Passive', 'autonomy.set', { level: 1 }], ['L2 Assist', 'autonomy.set', { level: 2 }],
    ['L3 Co-Pilot', 'autonomy.set', { level: 3 }], ['L4 Idle Life', 'autonomy.set', { level: 4 }],
    ['Approve (2)', 'approvals.approve_next', {}], ['Deny', 'approvals.deny_next', {}], ['Wake Droid', 'droid.wake_ritual', {}],
    [/^Mic:/, 'duplex.toggle', {}], [/^Eyes/, 'droid.eyes_cycle', {}], [/^Vision:/, 'droid.live_vision_toggle', {}],
    [/^Screen:/, 'screen.toggle', {}], [/^Watch-Along:/, 'watch.toggle', {}], [/^Media Audio:/, 'audio.output_toggle', {}],
    [/^Aux Light:/, 'droid.headlights_toggle', {}],
  ] as const) {
    await click(name, '/api/deck/action', { action, args });
  }
  await click('Privacy mode', '/v1/system/modules', { preset: 'privacy' });
  await click(/^Demo input:/, '/v1/system/modules', { module: 'demo', enabled: true });
  await selectAuditedOption(page.getByLabel('Default TTS Engine'), 'kokoro');
  await page.getByLabel('Your Name').fill('Audit operator revised');
  await selectAuditedOption(page.getByLabel('Agent Architecture'), 'challenger');
  await selectAuditedOption(page.getByLabel('Social Style'), 'calm_focused');
  await click('Save OS1 Calibration', '/v1/identity/calibration', {
    voice_engine: 'kokoro', owner_name: 'Audit operator revised', architecture_mode: 'challenger', social_style: 'calm_focused',
  });

  await click('Arm Motion', '/v1/safety/arm', { reason: 'studio_operator' });
  await click('Disarm Motion', '/v1/safety/disarm', { reason: 'studio_operator' });
  await click('Emergency Stop (Latch)', '/v1/system/estop', { active: true, reason: 'studio_droid_tab' });
  await expect(page.getByRole('status').filter({ hasText: 'Durable E-Stop latched' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Arm Motion', exact: true })).toBeHidden();
  await click('Release E-Stop', '/v1/system/estop', { active: false, reason: 'studio_operator_release' });
  await expect(page.getByRole('status').filter({ hasText: 'remain DISARMED' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Arm Motion', exact: true })).toBeVisible();
  deviceOffline = true;
  const mic = page.getByRole('button', { name: /^Mic:/ });
  await mic.click();
  await expect(page.getByRole('status').filter({ hasText: 'Droid controls could not reach the device service' })).toBeVisible();
  await expect(mic).toBeEnabled();
  await page.getByRole('button', { name: 'Privacy mode', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Preset Privacy mode: device service unavailable' })).toBeVisible();
  expect(browserErrors).toEqual([]);
  await page.getByRole('link', { name: /^Stream Deck/ }).click();
  await expect(page).toHaveURL(/#stream-deck$/);
  await page.goBack();
  await page.getByRole('button', { name: 'Back to Chat' }).click();
  await expect(page).toHaveURL(/#chat$/);
});

for (const width of [390, 565, 1440]) test(`embedded Droid action buttons are reachable with simulated inputs at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  const state = { sleeping: false, camera: 'ready', pose: { pan_deg: 0, tracking: false }, reflex: { auto_park_enabled: true, idle_park_s: 600 } };
  await page.route('**/v1/droid/status', route => route.fulfill({ json: state }));
  await page.route('**/v1/droid/camera-stream', route => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>' }));
  const actions: unknown[] = [];
  const power: string[] = [];
  for (const action of ['wake', 'sleep']) await page.route(`**/v1/droid/${action}`, route => {
    power.push(action);
    state.sleeping = action === 'sleep';
    state.camera = state.sleeping ? 'parked' : 'ready';
    return route.fulfill({ json: { ok: true, ...state, hardware_dispatched: true } });
  });
  await page.route('**/v1/droid/reflex', route => {
    state.reflex.auto_park_enabled = route.request().postDataJSON().auto_park_enabled;
    return route.fulfill({ json: { ok: true, reflex: state.reflex } });
  });
  await page.route('**/v1/embodiment/droid/act', async route => {
    const data = route.request().postDataJSON();
    actions.push(data);
    if (data.action === 'track_person') state.pose.tracking = data.params.enabled;
    if (data.action === 'look_at') state.pose.pan_deg = data.params.pan_deg;
    if (data.action === 'center') state.pose.pan_deg = 0;
    await route.fulfill({ json: { ok: true, hardware_dispatched: true, pose: state.pose } });
  });
  await page.goto('/#ai-droid');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const droid = nativeFeature(page);
  const panel = droid.locator('.jg-droid-panel');
  const frame = await panel.evaluate(() => location.pathname + location.search);
  const report = [{ route: 'ai-droid', frame, state: 'page: Embedded Droid', controls: await inventoryControls(panel) }];
  const mode = droid.getByRole('switch', { name: /Droid Mode:/ });
  await expect(mode).toHaveAttribute('aria-checked', 'true');
  await mode.click();
  await expect(mode).toHaveAttribute('aria-checked', 'false');
  await expect(droid.getByRole('button', { name: 'Look Left', exact: true })).toBeDisabled();
  report.push({ route: 'ai-droid', frame, state: 'page: Embedded Droid asleep', controls: await inventoryControls(panel) });
  await droid.getByRole('button', { name: 'Wake Droid', exact: true }).click();
  await expect(mode).toHaveAttribute('aria-checked', 'true');
  await droid.getByRole('button', { name: 'Go to Sleep', exact: true }).click();
  await expect(mode).toHaveAttribute('aria-checked', 'false');
  await mode.click();
  await expect(mode).toHaveAttribute('aria-checked', 'true');
  await droid.getByRole('button', { name: 'Auto-Park: 10m', exact: true }).click();
  await expect(droid.getByRole('button', { name: 'Auto-Park: OFF', exact: true })).toBeVisible();
  await droid.getByRole('button', { name: 'Auto-Park: OFF', exact: true }).click();
  await expect(droid.getByRole('button', { name: 'Auto-Park: 10m', exact: true })).toBeVisible();
  await droid.getByRole('button', { name: 'Look Left', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('status').filter({ hasText: 'Look Left: command sent to camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Center Gimbal', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('status').filter({ hasText: 'Center Gimbal: command sent to camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Look Right', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('status').filter({ hasText: 'command sent to camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Track Face', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('button', { name: 'Stop Face Tracking', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await droid.getByRole('button', { name: 'Stop Face Tracking', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('button', { name: 'Track Face', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await droid.getByRole('button', { name: 'Start Live Camera', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('img', { name: 'Live Droid camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Stop Live Camera', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('img', { name: 'Live Droid camera' })).toBeHidden();
  expect(actions).toEqual([
    { action: 'look_at', params: { pan_deg: -35, tilt_deg: 0 } },
    { action: 'center', params: {} },
    { action: 'look_at', params: { pan_deg: 35, tilt_deg: 0 } },
    { action: 'track_person', params: { enabled: true } },
    { action: 'track_person', params: { enabled: false } },
  ]);
  expect(power).toEqual(['sleep', 'wake', 'sleep', 'wake']);
  await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
});
