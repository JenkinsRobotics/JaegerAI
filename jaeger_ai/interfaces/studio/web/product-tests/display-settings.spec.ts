import { expect, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Display settings save each field independently at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = {
      panel: { width: 64, height: 32, brightness: 0.5, gamma: 2.2, order: 'RGB', rotate: 0, flip: false, fps: 30 },
      stream: { width: 512, height: 512, fps: 30, gpu: 'webgpu' },
      player: { avatar: '' },
      players: { most: 4 },
    };
    const writes: object[] = [];
    let offline = false;
    let releaseWidth: (() => void) | undefined;
    const pendingWidth = new Promise<void>(resolve => { releaseWidth = resolve; });
    await page.route(url => url.pathname === '/settings', async route => {
      if (route.request().method() === 'POST') {
        const update = route.request().postDataJSON() as Partial<typeof settings>;
        writes.push(update);
        if (offline) return route.abort('connectionrefused');
        if (update.panel?.width === 79) await pendingWidth;
        for (const [section, fields] of Object.entries(update)) {
          Object.assign(settings[section as keyof typeof settings], fields);
        }
      }
      return route.fulfill({ json: { settings, restart: [] } });
    });
    await page.goto('/#display-settings');
    const panel = page.locator('.settings section').filter({ has: page.getByRole('heading', { name: 'Hardware panel' }) });
    const stream = page.locator('.settings section').filter({ has: page.getByRole('heading', { name: 'Avatar stream' }) });
    const players = page.locator('.settings section').filter({ has: page.getByRole('heading', { name: 'Avatar and players' }) });
    const status = page.locator('.settings').getByRole('status');
    const panelWidth = panel.getByRole('spinbutton', { name: /Width/i });
    const panelHeight = panel.getByRole('spinbutton', { name: /Height/i });
    await expect(panelWidth).toHaveValue('64');
    await panelWidth.fill('80');
    await panelWidth.press('Enter');
    await panelHeight.focus();
    await expect(status).toContainText('Applied');
    expect(writes).toEqual([{ panel: { width: 80 } }]);
    expect(settings.stream.width).toBe(512);

    await panelHeight.fill('0');
    await panelHeight.press('Tab');
    await expect(panelHeight).toHaveValue('32');
    expect(writes).toHaveLength(1);

    offline = true;
    await panelHeight.fill('48');
    await panelHeight.press('Enter');
    await expect(status).toHaveText('Jaeger AI is not answering.');
    expect(settings.panel.height).toBe(32);
    offline = false;
    await panelHeight.press('Enter');
    await expect.poll(() => settings.panel.height).toBe(48);

    await panelWidth.fill('79');
    await panelWidth.press('Enter');
    await expect.poll(() => writes.at(-1)).toEqual({ panel: { width: 79 } });
    await panelWidth.fill('80');
    releaseWidth?.();
    await expect.poll(() => settings.panel.width).toBe(79);
    await expect(panelWidth).toHaveValue('80');
    await panelWidth.press('Tab');
    await expect.poll(() => settings.panel.width).toBe(80);

    const numeric = [
      [panel.getByRole('spinbutton', { name: /Brightness/ }), '0.7', { panel: { brightness: 0.7 } }],
      [panel.getByRole('spinbutton', { name: /Gamma/ }), '2.4', { panel: { gamma: 2.4 } }],
      [stream.getByRole('spinbutton', { name: /Width/i }), '640', { stream: { width: 640 } }],
      [stream.getByRole('spinbutton', { name: /Height/i }), '480', { stream: { height: 480 } }],
      [stream.getByRole('spinbutton', { name: 'Frames a second' }), '25', { stream: { fps: 25 } }],
      [players.getByRole('spinbutton', { name: 'Most players at once' }), '3', { players: { most: 3 } }],
    ] as const;
    for (const [input, value, patch] of numeric) {
      await input.fill(value);
      await input.press('Tab');
      await expect.poll(() => writes.at(-1)).toEqual(patch);
    }
    const choices = [
      [panel.getByRole('combobox', { name: 'Colour order' }), 'BGR', { panel: { order: 'BGR' } }],
      [panel.getByRole('combobox', { name: /Mounted turned/ }), '90', { panel: { rotate: 90 } }],
      [panel.getByRole('combobox', { name: 'Mounted mirrored' }), 'yes', { panel: { flip: true } }],
      [stream.getByRole('combobox', { name: /3D drawn with/ }), 'webgl', { stream: { gpu: 'webgl' } }],
    ] as const;
    for (const [select, value, patch] of choices) {
      await selectAuditedOption(select, value);
      await expect.poll(() => writes.at(-1)).toEqual(patch);
    }
    const avatar = players.getByRole('textbox', { name: /^Avatar/ });
    await avatar.fill('fixture-avatar');
    await avatar.press('Tab');
    await expect.poll(() => settings.player.avatar).toBe('fixture-avatar');
    await page.reload();
    await expect(panelWidth).toHaveValue('80');
    await expect(panelHeight).toHaveValue('48');
    await expect(stream.getByRole('spinbutton', { name: /Width/i })).toHaveValue('640');
    await expect(stream.getByRole('spinbutton', { name: /Height/i })).toHaveValue('480');
    await expect(avatar).toHaveValue('fixture-avatar');
  });
}
