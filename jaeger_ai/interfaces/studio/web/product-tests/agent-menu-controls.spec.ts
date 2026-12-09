import { expect, inventoryControls, test } from './audit-fixture';
import type { Conversation, Settings, State } from '../src/types';

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  test(`agent menu keeps Stop available while settings save on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const stateResponse = await page.request.get('/api/conversation');
    const conversation: Conversation = await stateResponse.json();
    const state: State = { ...conversation.state, status: 'ready', queued: 0, ready: true, robot_name: 'Fixture Agent' };
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    settings.voice = { ...settings.voice, enabled: false, speak_replies: false, microphone_enabled: false };
    settings.avatar = { ...settings.avatar, enabled: false };
    await page.route('**/api/state', request => request.fulfill({ json: state }));
    await page.route('**/api/conversation', request => request.fulfill({ json: { ...conversation, state } }));
    await page.route('**/api/settings', request => request.fulfill({ json: settings }));
    const voicePatches: unknown[] = [];
    const avatars: boolean[] = [];
    const power: unknown[] = [];
    let releaseVoice!: () => void;
    let releaseStop!: () => void;
    const waitingVoice = new Promise<void>(resolve => { releaseVoice = resolve; });
    const waitingStop = new Promise<void>(resolve => { releaseStop = resolve; });
    await page.route('**/api/chat/settings', async request => {
      const { voice } = request.request().postDataJSON();
      voicePatches.push(voice);
      if (voicePatches.length === 1) await waitingVoice;
      Object.assign(settings.voice, voice);
      if (voice.speak_replies === true) settings.voice.enabled = true;
      return request.fulfill({ json: { settings, state, restarted: false } });
    });
    await page.route('**/api/avatar/settings', request => {
      const avatar = request.request().postDataJSON();
      avatars.push(avatar.enabled);
      settings.avatar = avatar;
      return request.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/stop', async request => {
      power.push({ action: 'stop', body: request.request().postDataJSON() });
      if (power.length === 1) {
        await waitingStop;
        return request.fulfill({ json: { ok: false, error: 'Fixture could not stop work' } });
      }
      if (power.length === 2) return request.fulfill({ status: 503, json: { error: 'Fixture Gateway unavailable' } });
      return request.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/start', request => {
      power.push({ action: 'start', body: request.request().postDataJSON() });
      state.status = 'starting';
      return request.fulfill({ json: { ok: true, status: 'starting' } });
    });

    await page.goto(`/#${route}`);
    const trigger = page.getByRole('button', { name: 'Fixture Agent', exact: true });
    await trigger.click();
    const menu = page.getByRole('dialog', { name: 'Fixture Agent', exact: true });
    const stop = menu.getByRole('button', { name: 'Stop agent work', exact: true });
    const speak = menu.getByRole('switch', { name: 'Speak replies' });
    const listen = menu.getByRole('switch', { name: 'Listen on the microphone' });
    const avatar = menu.getByRole('switch', { name: 'Avatar animation' });
    const status = menu.getByRole('status');
    const errors = menu.getByRole('alert');
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const capture = async (view: string) => report.push({ route, frame: '/', state: view, controls: await inventoryControls(menu) });
    await expect(speak).toHaveAttribute('aria-checked', 'false');
    await capture('dialog: Agent menu with ready agent');
    try {
      await speak.click();
      await expect.poll(() => voicePatches.length).toBe(1);
      await expect(listen).toBeDisabled();
      await expect(stop).toBeEnabled({ timeout: 1500 });
      await capture('dialog: Agent menu while voice settings save');
      await stop.click();
      await expect.poll(() => power.length).toBe(1);
      await expect(status).toContainText('Requesting stop');
      await expect(stop).toBeDisabled();
      await capture('dialog: Agent menu with stop request pending');
      releaseStop();
      await expect(errors).toContainText('Fixture could not stop work');
      await expect(stop).toBeEnabled();
      await stop.click();
      await expect(errors).toContainText('Fixture Gateway unavailable');
      await stop.click();
      await expect(status).toContainText('Stop requested');
      await expect(errors).toHaveCount(0);
      await expect(stop).toBeEnabled();
    } finally {
      releaseStop();
      releaseVoice();
    }

    await expect(speak).toHaveAttribute('aria-checked', 'true');
    await listen.click();
    await expect(listen).toHaveAttribute('aria-checked', 'true');
    await listen.click();
    await expect(listen).toHaveAttribute('aria-checked', 'false');
    await speak.click();
    await expect(speak).toHaveAttribute('aria-checked', 'false');
    await avatar.click();
    await expect(avatar).toHaveAttribute('aria-checked', 'true');
    await avatar.click();
    await expect(avatar).toHaveAttribute('aria-checked', 'false');

    // The operator remains ready after Stop. A later offline update exposes Start.
    state.status = 'offline';
    state.ready = false;
    const start = menu.getByRole('button', { name: 'Start agent', exact: true });
    await expect(start).toBeEnabled();
    await capture('dialog: Agent menu with offline agent');
    await start.click();
    await expect(status).toContainText('Start requested');
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await expect(trigger).toBeFocused();
    expect(voicePatches).toEqual([
      { speak_replies: true },
      { enabled: true, microphone_enabled: true, speak_replies: true },
      { microphone_enabled: false },
      { speak_replies: false },
    ]);
    expect(avatars).toEqual([true, false]);
    expect(power).toEqual([
      ...Array.from({ length: 3 }, () => ({ action: 'stop', body: {} })),
      { action: 'start', body: {} },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
