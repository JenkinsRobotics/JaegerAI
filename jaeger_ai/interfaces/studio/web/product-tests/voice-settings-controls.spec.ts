import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Voice settings save only edited fields and preserve concurrent changes at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = await (await page.request.get('/api/settings')).json();
    const original = { ...settings.voice, enabled: false, microphone_enabled: false, voice: 'af_heart', hearing: 'base', output_device: null, input_device: null };
    settings.voice = original;
    const writes: { path: string; payload: Record<string, unknown> }[] = [];
    let rejected = true;
    await page.route('**/api/settings', request => {
      if (request.request().method() === 'GET') return request.fulfill({ json: settings });
      writes.push({ path: '/api/settings', payload: request.request().postDataJSON() });
      return request.fulfill({ status: 409, json: { error: 'Voice changes must use the scoped fixture endpoint.' } });
    });
    await page.route('**/api/settings/patch', request => {
      const payload = request.request().postDataJSON();
      writes.push({ path: '/api/settings/patch', payload });
      if (rejected) {
        rejected = false;
        return request.fulfill({ status: 503, json: { error: 'Audio settings temporarily unavailable.' } });
      }
      if (Object.keys(payload.changes.voice).some(key => settings.voice[key] !== payload.expected.voice[key])) {
        return request.fulfill({ status: 409, json: { error: 'Voice settings changed in another window.' } });
      }
      settings.voice = { ...settings.voice, ...payload.changes.voice };
      return request.fulfill({ json: { settings, restarted: true } });
    });
    await page.route('**/api/device', request => request.fulfill({ json: { audio_devices: [
      { id: 17, name: 'Fixture speaker', inputs: 0, outputs: 2 },
      { id: 29, name: 'Fixture microphone', inputs: 1, outputs: 0 },
    ] } }));
    await page.goto('/#voice');
    const panel = page.locator('.settings-page');
    const save = panel.getByRole('button', { name: 'Save & apply', exact: true });
    const enabled = panel.getByRole('checkbox', { name: 'Enable the existing speech and hearing pipeline' });
    const listen = panel.getByRole('checkbox', { name: 'Listen on the selected microphone' });
    const voice = panel.getByRole('textbox', { name: 'Kokoro voice' });
    const hearing = panel.getByRole('textbox', { name: 'Whisper model' });
    const speaker = panel.getByRole('combobox', { name: 'Speaker', exact: true });
    const microphone = panel.getByRole('combobox', { name: 'Microphone', exact: true });
    await expect(voice).toHaveValue(original.voice);
    await expect(speaker.getByRole('option', { name: 'Fixture microphone' })).toHaveCount(0);
    await expect(microphone.getByRole('option', { name: 'Fixture speaker' })).toHaveCount(0);
    const report = [{ route: 'voice', frame: '/', state: 'page: Voice configuration', controls: await inventoryControls(panel) }];
    await enabled.check();
    await listen.check();
    await voice.fill('af_bella');
    await hearing.fill('small');
    await selectAuditedOption(speaker, '17');
    await selectAuditedOption(microphone, '29');
    settings.voice = { ...original, speak_replies: !original.speak_replies };
    await save.click();
    expect(writes[0]?.path).toBe('/api/settings/patch');
    await expect(page.getByRole('alert').filter({ hasText: 'Audio settings temporarily unavailable.' })).toBeVisible();
    await expect(voice).toHaveValue('af_bella');
    await expect(microphone).toHaveValue('29');
    await save.click();
    await expect(page.getByRole('status').filter({ hasText: /settings saved/i })).toBeVisible();
    const changes = { enabled: true, microphone_enabled: true, voice: 'af_bella', hearing: 'small', output_device: 17, input_device: 29 };
    const expected = Object.fromEntries(Object.keys(changes).map(key => [key, original[key]]));
    expect(writes).toEqual(Array.from({ length: 2 }, () => ({
      path: '/api/settings/patch', payload: { changes: { voice: changes }, expected: { voice: expected } },
    })));
    expect(settings.voice.speak_replies).toBe(!original.speak_replies);
    await expect(save).toBeDisabled();
    await page.reload();
    await expect(voice).toHaveValue(changes.voice);
    await expect(hearing).toHaveValue(changes.hearing);
    await expect(speaker).toHaveValue('17');
    await expect(microphone).toHaveValue('29');
    await expect(enabled).toBeChecked();
    await expect(listen).toBeChecked();
    await voice.fill('af_nova');
    settings.voice = { ...settings.voice, voice: 'af_sarah' };
    await save.click();
    await expect(page.getByRole('alert').filter({ hasText: 'Voice settings changed in another window.' })).toBeVisible();
    await expect(voice).toHaveValue('af_nova');
    expect(settings.voice.voice).toBe('af_sarah');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
