import { expect, inventoryControls, nativeFeature, openSettings, selectAuditedOption, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Voice and Droid settings preserve preferences and require confirmed camera state on ${route} at ${width}px`, async ({ page }, info) => {
    await page.addInitScript(() => {
      const devices = new EventTarget();
      Object.assign(devices, {
        enumerateDevices: async () => [{ kind: 'audioinput', deviceId: 'fixture-mic', label: 'Fixture Microphone' }],
        getUserMedia: async (constraints: MediaStreamConstraints) => {
          sessionStorage.setItem('fixtureMicRequest', JSON.stringify(constraints));
          throw new DOMException('Fixture permission denied', 'NotAllowedError');
        },
      });
      Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: devices });
      const synthesis = new EventTarget();
      Object.assign(synthesis, { getVoices: () => [
        { voiceURI: 'fixture-voice', name: 'Fixture Voice', lang: 'en-US' },
      ] });
      Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: synthesis });
    });
    let cameraOffline = true;
    let reflexOffline = true;
    let estop = true;
    let awake = false;
    let rejectSave = true;
    let rejectSleep = true;
    const reflex = { auto_park_enabled: true, idle_park_s: 600 };
    const writes: unknown[] = [];
    const motions: string[] = [];
    let releaseWake!: () => void;
    const waitForWake = new Promise<void>(resolve => { releaseWake = resolve; });
    await page.route(url => /\/v1\/droid\/(reflex|status|wake|sleep)$/.test(url.pathname), async request => {
      const endpoint = new URL(request.request().url()).pathname.split('/').at(-1);
      const method = request.request().method();
      if (endpoint === 'status') {
        if (cameraOffline) return request.abort('connectionrefused');
        return request.fulfill({ json: { ok: true, awake, sleeping: !awake, estop_active: estop } });
      }
      if (endpoint === 'reflex') {
        if (reflexOffline) return request.abort('connectionrefused');
        if (method === 'POST') {
          const body = request.request().postDataJSON();
          writes.push(body);
          if (rejectSave) return request.abort('connectionrefused');
          Object.assign(reflex, body);
        }
        return request.fulfill({ json: { ok: true, reflex } });
      }
      motions.push(endpoint!);
      if (endpoint === 'wake' && estop) return request.fulfill({ status: 409, json: { ok: false, error: 'estop_active' } });
      if (endpoint === 'wake') await waitForWake;
      if (endpoint === 'sleep' && rejectSleep) return request.fulfill({ json: { ok: false, error: 'Fixture camera did not park.' } });
      awake = endpoint === 'wake';
      return request.fulfill({ json: { ok: true, awake, sleeping: !awake } });
    });
    let panel = await openSettings(page, route, width, 'Voice & Droid');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const status = (message: string) => panel.getByRole('status').filter({ hasText: message });
    const voice = panel.getByRole('switch', { name: 'Enable Droid Voice' });
    const wake = panel.getByRole('button', { name: 'Wake Droid', exact: true });
    const autoPark = panel.getByRole('switch', { name: 'Auto-park camera' });
    const seconds = panel.getByRole('spinbutton', { name: 'Idle auto-park timeout (seconds)' });
    const save = panel.getByRole('button', { name: 'Save', exact: true });
    await expect(wake).toBeDisabled({ timeout: 4000 });
    await expect(status('Droid state unavailable.')).toBeVisible();
    const retryReflex = panel.getByRole('button', { name: 'Retry camera auto-park settings' });
    await expect(retryReflex).toBeVisible();
    await capture('Droid and reflex reads unavailable');
    reflexOffline = false;
    await retryReflex.click();
    await expect(autoPark).toBeEnabled();
    await capture('Droid state unavailable with reflex settings loaded');
    const microphone = panel.getByRole('combobox', { name: 'Microphone' });
    const speech = panel.getByRole('combobox', { name: 'Voice', exact: true });
    const language = panel.getByRole('combobox', { name: 'Voice language' });
    await voice.click();
    await expect(voice).toHaveAttribute('aria-checked', 'false');
    await selectAuditedOption(microphone, 'fixture-mic');
    await selectAuditedOption(speech, 'fixture-voice');
    await selectAuditedOption(language, 'es-ES');
    await seconds.fill('4000');
    await expect(save).toBeDisabled();
    expect(writes).toEqual([]);
    await seconds.fill('300');
    await capture('Droid reflex timeout ready to save');
    await save.click();
    await expect(status('Could not save camera auto-park.')).toBeVisible();
    await expect(seconds).toHaveValue('300');
    expect(reflex.idle_park_s).toBe(600);
    rejectSave = false;
    await autoPark.click();
    await expect(autoPark).toHaveAttribute('aria-checked', 'false');
    await expect(seconds).toHaveValue('300');
    expect(reflex.idle_park_s).toBe(600);
    await save.click();
    await expect(status('Saved camera auto-park')).toBeVisible();
    expect(writes).toEqual([{ idle_park_s: 300 }, { auto_park_enabled: false }, { idle_park_s: 300 }]);

    cameraOffline = false;
    const refresh = panel.getByRole('button', { name: 'Refresh Droid state' });
    await refresh.click();
    await expect(wake).toBeDisabled();
    await expect(panel.getByText('Emergency Stop is active.')).toBeVisible();
    await capture('Droid wake blocked by Emergency Stop');
    estop = false;
    await refresh.click();
    await expect(wake).toBeEnabled();
    await capture('Droid camera parked and awake control enabled');
    try {
      await wake.click();
      await expect.poll(() => motions).toEqual(['wake']);
      await expect(wake).toBeDisabled();
      await expect(refresh).toBeDisabled();
      await expect(autoPark).toBeEnabled();
      await capture('Droid wake in flight');
    } finally {
      releaseWake();
    }
    const sleep = panel.getByRole('button', { name: 'Sleep & Park Camera', exact: true });
    await expect(sleep).toBeVisible();
    await capture('Droid camera awake and sleep control enabled');
    await sleep.click();
    await expect(status('Fixture camera did not park.')).toBeVisible();
    await expect(sleep).toBeEnabled();
    rejectSleep = false;
    await sleep.click();
    await expect(wake).toBeEnabled();
    expect(motions).toEqual(['wake', 'sleep', 'sleep']);

    await page.reload();
    panel = await openSettings(page, route, width, 'Voice & Droid');
    await expect(voice).toHaveAttribute('aria-checked', 'false');
    await expect(microphone).toHaveValue('fixture-mic');
    await expect(speech).toHaveValue('fixture-voice');
    await expect(language).toHaveValue('es-ES');
    await expect(autoPark).toHaveAttribute('aria-checked', 'false');
    await expect(seconds).toHaveValue('300');
    await page.goto('/#ai-droid');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const live = nativeFeature(page);
    const droidPanel = live.locator('.jg-droid-panel');
    const startVoice = live.getByRole('button', { name: 'Start Droid Conversation' });
    await expect(droidPanel).toBeVisible();
    await expect(startVoice).toHaveCount(0);
    await openSettings(page, route, width, 'Voice & Droid');
    await voice.click();
    await expect(voice).toHaveAttribute('aria-checked', 'true');
    awake = true;
    await page.goto('/#ai-droid');
    await expect(live.getByText('Open the camera and floating voice orb.', { exact: true })).toBeVisible();
    const voiceLauncher = live.getByRole('group', { name: 'Droid voice' });
    report.push({ route: 'ai-droid', frame: await voiceLauncher.evaluate(() => location.pathname + location.search),
      state: 'Droid voice launcher with fixture microphone selected', controls: await inventoryControls(voiceLauncher) });
    await startVoice.click();
    await expect(voiceLauncher.getByRole('alert')).toContainText('Microphone unavailable.');
    const constraints = await voiceLauncher.evaluate(() => JSON.parse(sessionStorage.getItem('fixtureMicRequest')!));
    expect(constraints.audio.deviceId).toEqual({ exact: 'fixture-mic' });
    expect(motions).toEqual(['wake', 'sleep', 'sleep']);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
