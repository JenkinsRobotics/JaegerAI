import { expect, selectAuditedOption, test } from './audit-fixture';

for (const route of ['outputs', 'config-outputs']) for (const width of [390, 565, 1440]) {
  test(`Display outputs switches speaker and microphone independently on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = await (await page.request.get('/api/settings')).json();
    const device = await (await page.request.get('/api/device')).json();
    const fixtures = [
      { id: 17, name: 'Fixture speaker', inputs: 0, outputs: 2 },
      { id: 29, name: 'Fixture microphone', inputs: 1, outputs: 0 },
    ];
    const disabledVoice = { ...settings.voice, enabled: false, speak_replies: true, microphone_enabled: true, input_device: null, output_device: null };
    settings.voice = { ...disabledVoice };
    const patches: Record<string, unknown>[] = [];
    let shouldFail = true;
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/device', route => route.fulfill({ json: { ...device, audio_devices: fixtures } }));
    await page.route('**/api/chat/settings', route => {
      const { voice } = route.request().postDataJSON();
      patches.push(voice);
      if (shouldFail) return route.fulfill({ status: 503, json: { error: 'Fixture sound settings unavailable' } });
      settings.voice = { ...settings.voice, ...voice };
      return route.fulfill({ json: { settings } });
    });

    await page.goto(`/#${route}`);
    const outputs = page.locator('.outputs');
    const details = outputs.getByRole('complementary', { name: 'Details' });
    const speaker = outputs.getByRole('switch', { name: 'Speaker on' });
    const microphone = outputs.getByRole('switch', { name: 'Microphone on' });
    await expect(speaker).toBeInViewport();
    await expect(microphone).toBeInViewport();
    await expect(speaker).not.toBeChecked();
    await expect(microphone).not.toBeChecked();
    await speaker.click();
    await expect(outputs.getByRole('alert')).toHaveText('Fixture sound settings unavailable');
    await expect(speaker).not.toBeChecked();
    shouldFail = false;
    await speaker.click();
    await expect(speaker).toBeChecked({ timeout: 3000 });
    await expect(microphone).not.toBeChecked();
    expect(patches[1]).toEqual({ enabled: true, speak_replies: true, microphone_enabled: false });
    await microphone.click();
    await expect(microphone).toBeChecked();
    await expect(speaker).toBeChecked();
    expect(patches.at(-1)).toEqual({ microphone_enabled: true });
    await microphone.click();
    await expect(microphone).not.toBeChecked();
    await expect(speaker).toBeChecked();

    await outputs.getByRole('button', { name: /^Speaker/ }).click();
    const speak = details.getByRole('switch', { name: 'Speak replies' });
    await expect(speak).toBeChecked();
    const speakerDevice = details.getByRole('combobox', { name: 'Device' });
    await expect(speakerDevice.getByRole('option', { name: 'Fixture microphone' })).toHaveCount(0);
    await selectAuditedOption(speakerDevice, '17');
    await expect.poll(() => settings.voice.output_device).toBe(17);
    await speak.click();
    await expect(speaker).not.toBeChecked();
    expect(patches.at(-1)).toEqual({ speak_replies: false });

    settings.voice = { ...disabledVoice, output_device: 17 };
    await page.reload();
    await expect(speaker).not.toBeChecked();
    await microphone.click();
    await expect(microphone).toBeChecked();
    await expect(speaker).not.toBeChecked();
    expect(patches.at(-1)).toEqual({ enabled: true, microphone_enabled: true, speak_replies: false });

    await outputs.getByRole('button', { name: /^Microphone/ }).click();
    const listen = details.getByRole('switch', { name: 'Listen on this microphone' });
    await expect(listen).toBeChecked();
    const micDevice = details.getByRole('combobox', { name: 'Device' });
    await expect(micDevice.getByRole('option', { name: 'Fixture speaker' })).toHaveCount(0);
    await selectAuditedOption(micDevice, '29');
    await expect.poll(() => settings.voice.input_device).toBe(29);
    await listen.click();
    await expect(microphone).not.toBeChecked();
    expect(patches.at(-1)).toEqual({ microphone_enabled: false });
    await details.getByRole('button', { name: 'More in Voice settings' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'voice');
  });
}

for (const route of ['outputs', 'config-outputs']) for (const width of [390, 565, 1440]) {
  test(`Display outputs filters, creates and configures a fixture display on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      const opened = new Set<string>();
      const startup = new Set<string>();
      const calls: { method: string; args: unknown[] }[] = [];
      Object.assign(window, {
        outputFixtureCalls: calls,
        pywebview: { api: {
          open_display: async (id: string, name: string, size: number) => {
            calls.push({ method: 'open', args: [id, name, size] });
            opened.add(id);
            return true;
          },
          close_display: async (id: string) => {
            calls.push({ method: 'close', args: [id] });
            return opened.delete(id);
          },
          open_displays: async () => [...opened],
          display_startup: async (id: string, on: boolean, name: string, size: number) => {
            calls.push({ method: 'startup', args: [id, on, name, size] });
            if (on) startup.add(id); else startup.delete(id);
            return [...startup];
          },
          startup_displays: async () => [...startup],
        } },
      });
    });
    await page.route('**/api/avatar', route => route.fulfill({ json: { enabled: false, url: '', error: '' } }));
    await page.route('**/hardware/stream*', route => route.fulfill({ status: 503, body: 'Synthetic panel stream is disconnected' }));
    await page.goto(`/#${route}`);
    const outputs = page.locator('.outputs');
    const details = outputs.getByRole('complementary', { name: 'Details' });
    const search = outputs.getByRole('searchbox', { name: 'Filter outputs' });
    const table = outputs.getByRole('table');
    const filter = (name: string) => outputs.getByRole('group', { name: 'Kind of output' }).getByRole('button', { name, exact: true });
    await filter('Sound').click();
    await expect(table.getByRole('button', { name: /^Speaker/ })).toBeVisible();
    await expect(table.getByRole('button', { name: /^Hardware panel/ })).toBeHidden();
    await filter('All').click();
    await expect(filter('All')).toHaveAttribute('aria-pressed', 'true');
    await expect(table.getByRole('button', { name: /^Speaker/ })).toBeVisible();
    await expect(table.getByRole('button', { name: /^Hardware panel/ })).toBeVisible();
    await filter('Sound').click();
    await search.fill('absent fixture display');
    await expect(outputs.getByText('No output matches.')).toBeVisible();
    await outputs.getByRole('button', { name: 'New display' }).click();
    await expect(search).toHaveValue('');
    await expect(filter('All')).toHaveAttribute('aria-pressed', 'true');
    await expect(details.getByRole('heading', { name: 'Display 1' })).toBeVisible();
    await details.getByRole('textbox', { name: 'Name' }).fill('Fixture display');
    await filter('Displays').click();
    await expect(table.getByRole('button', { name: /^Speaker/ })).toBeHidden();
    const size = details.getByRole('combobox', { name: 'Size' });
    for (const value of ['256', '512', '1024']) await selectAuditedOption(size, value);
    const launch = details.getByRole('switch', { name: 'Open in a window' });
    const autostart = details.getByRole('switch', { name: 'Open at startup, where I leave it' });
    await expect(launch).not.toBeChecked();
    await autostart.click();
    await expect(autostart).toBeChecked();
    await expect(launch).toBeChecked();
    const id = await page.evaluate(() => JSON.parse(localStorage.getItem('virtual-displays') ?? '[]')[0].id as string);
    const calls = () => page.evaluate(() => (window as Window & { outputFixtureCalls: { method: string; args: unknown[] }[] }).outputFixtureCalls);
    expect((await calls()).slice(0, 2)).toEqual([
      { method: 'open', args: [id, 'Fixture display', 1024] },
      { method: 'startup', args: [id, true, 'Fixture display', 1024] },
    ]);
    await autostart.click();
    await expect(autostart).not.toBeChecked();
    await expect(launch).toBeChecked();
    await launch.click();
    await expect(launch).not.toBeChecked();

    const view = outputs.getByRole('button', { name: 'View', exact: true });
    await view.click();
    await outputs.getByRole('menuitemradio', { name: 'Grid view' }).click();
    await expect(table).toBeHidden();
    const reveal = outputs.getByRole('button', { name: 'Details', exact: true });
    await reveal.click({ timeout: 5000 });
    await expect(details).toBeHidden();
    await reveal.click({ timeout: 5000 });
    const card = outputs.getByRole('button', { name: /^Fixture display/ });
    await card.press('Enter');
    await expect(card).toHaveAttribute('aria-pressed', 'true');
    await expect(details.getByRole('heading', { name: 'Fixture display' })).toBeVisible();

    const gridSwitch = outputs.getByRole('switch', { name: 'Fixture display on' });
    await gridSwitch.click();
    await expect(launch).toBeChecked();
    await details.getByRole('button', { name: 'Remove display' }).click();
    await expect(card).toBeHidden();
    expect(await page.evaluate(() => JSON.parse(localStorage.getItem('virtual-displays') ?? '[]'))).toEqual([]);
    expect(await calls()).toEqual([
      { method: 'open', args: [id, 'Fixture display', 1024] },
      { method: 'startup', args: [id, true, 'Fixture display', 1024] },
      { method: 'startup', args: [id, false, 'Fixture display', 1024] },
      { method: 'close', args: [id] },
      { method: 'open', args: [id, 'Fixture display', 1024] },
      { method: 'startup', args: [id, false, 'Fixture display', 1024] },
      { method: 'close', args: [id] },
    ]);
    await view.click();
    await outputs.getByRole('menuitemradio', { name: 'List view' }).click();
    await expect(table).toBeVisible();
    await table.getByRole('button', { name: /^Hardware panel/ }).click();
    await details.getByRole('button', { name: 'Change in Display settings' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'display-settings');
  });
}
