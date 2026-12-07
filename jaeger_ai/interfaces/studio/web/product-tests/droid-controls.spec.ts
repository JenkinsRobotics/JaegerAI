import { expect, test } from '@playwright/test';

test('Droid controls send the expected requests to simulated hardware', async ({ page }) => {
  let awake = false;
  let latched = false;
  let restartAvailable = true;
  let deviceOffline = false;
  const browserErrors: string[] = [];
  page.on('pageerror', error => browserErrors.push(error.message));
  const controls = /\/(?:v1\/(?:droid\/|watch\/|system\/(?:modules|estop)|identity\/calibration)|api\/(?:deck\/|product\/estop-restart))/;
  await page.route(controls, async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET') {
      const fixtures: Record<string, object> = {
        '/v1/droid/status': { awake, estop_latched: latched },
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
    if (path === '/api/product/estop-restart') {
      latched = restartAvailable;
      return route.fulfill({ status: restartAvailable ? 200 : 503, json: { ok: restartAvailable, restarting: restartAvailable } });
    }
    if (path === '/v1/system/estop') latched = true;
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
  const scan = page.getByRole('button', { name: 'Scan Room', exact: true });
  for (const [index, path] of ['/v1/droid/act', '/v1/droid/people/scan'].entries()) {
    const [request] = await Promise.all([
      page.waitForRequest(request => request.method() === 'POST' && new URL(request.url()).pathname === path, { timeout: 5000 }),
      scan.nth(index).click({ timeout: 5000 }),
    ]);
    expect(request.postDataJSON()).toMatchObject(index === 0 ? { action: 'look_around' } : { center_on_primary: true });
  }
  await expect(page.getByText('Simulated room scan')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Remember Face' })).toBeDisabled();
  await page.getByRole('textbox', { name: 'Name to remember' }).fill('Audit person');
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('guest');
  await click('Remember Face', '/v1/droid/people/enroll', { name: 'Audit person', role: 'guest', enroll_camera: true });
  await expect(page.getByText('Remembered Audit person')).toBeVisible();

  for (const [name, action, args] of [
    ['L1 Passive', 'autonomy.set', { level: 1 }], ['L2 Assist', 'autonomy.set', { level: 2 }],
    ['L3 Co-Pilot', 'autonomy.set', { level: 3 }], ['L4 Idle Life', 'autonomy.set', { level: 4 }],
    ['Approve (2)', 'approvals.approve_next', {}], ['Deny', 'approvals.deny_next', {}], ['Wake Droid', 'droid.wake_ritual', {}],
    [/^Mic:/, 'duplex.toggle', {}], [/^Eyes/, 'droid.eyes_cycle', {}], [/^Vision:/, 'droid.live_vision_toggle', {}],
    [/^Screen:/, 'screen.toggle', {}], [/^Watch-Along:/, 'watch.toggle', {}], [/^Media Audio:/, 'audio.output_toggle', {}],
    [/^Desk Light:/, 'droid.headlights_toggle', {}],
  ] as const) {
    await click(name, '/api/deck/action', { action, args });
  }
  await click('Privacy mode', '/v1/system/modules', { preset: 'privacy' });
  await click(/^Demo input:/, '/v1/system/modules', { module: 'demo', enabled: true });
  await page.getByLabel('Default TTS Engine').selectOption('kokoro');
  await page.getByLabel('Your Name').fill('Audit operator revised');
  await page.getByLabel('Agent Architecture').selectOption('challenger');
  await page.getByLabel('Social Style').selectOption('calm_focused');
  await click('Save OS1 Calibration', '/v1/identity/calibration', {
    voice_engine: 'kokoro', owner_name: 'Audit operator revised', architecture_mode: 'challenger', social_style: 'calm_focused',
  });

  await click('Emergency stop & restart', '/api/product/estop-restart', { reason: 'studio_droid_tab' });
  await expect(page.getByRole('status').filter({ hasText: 'restarting into standby' })).toBeVisible();
  restartAvailable = false;
  await click('Emergency stop & restart', '/v1/system/estop', { active: true });
  await expect(page.getByRole('status').filter({ hasText: 'Restart was unavailable' })).toBeVisible();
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

test('embedded Droid action buttons are reachable at phone width with simulated inputs', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  await page.route('**/v1/droid/status', route => route.fulfill({ json: { sleeping: false } }));
  await page.route('**/v1/droid/camera-stream', route => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>' }));
  const actions: unknown[] = [];
  await page.route('**/v1/embodiment/droid/act', async route => {
    const data = route.request().postDataJSON();
    actions.push(data);
    await route.fulfill({ json: { ok: true, hardware_dispatched: true, pose: { pan_deg: 35, tracking: data.action === 'track_person' } } });
  });
  await page.goto('/#ai-droid');
  const droid = page.frameLocator('.ai-feature iframe');
  await droid.getByRole('button', { name: 'Look Right', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('status').filter({ hasText: 'command sent to camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Track Face', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('button', { name: 'Stop Face Tracking', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await droid.getByRole('button', { name: 'Start Live Camera', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('img', { name: 'Live Droid camera' })).toBeVisible();
  await droid.getByRole('button', { name: 'Stop Live Camera', exact: true }).click({ timeout: 5000 });
  await expect(droid.getByRole('img', { name: 'Live Droid camera' })).toBeHidden();
  expect(actions).toEqual([
    { action: 'look_at', params: { pan_deg: 35, tilt_deg: 0 } },
    { action: 'track_person', params: { enabled: true } },
  ]);
});
