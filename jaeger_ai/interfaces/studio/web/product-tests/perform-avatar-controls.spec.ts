import { expect, inventoryControls, test } from './audit-fixture';
import type { Settings } from '../src/types';

for (const route of ['perform', 'config-perform']) for (const width of [390, 565, 1440]) {
  test(`Perform displays avatar configuration and enable outcomes on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      const open = window.open.bind(window);
      let rejectFirst = true;
      window.open = (...args) => {
        if (rejectFirst && args[0]?.toString().includes('surface=display')) {
          rejectFirst = false;
          return null;
        }
        return open(...args);
      };
    });
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    settings.avatar = { ...settings.avatar, enabled: false, pack: 'fixture-avatar' };
    const catalog = [{ id: 'fixture-avatar', name: 'Fixture avatar', representations: ['fixture-layout'],
      labels: { 'fixture-layout': 'Fixture layout' }, default_representation: 'fixture-layout' }];
    const view = () => ({ url: settings.avatar.enabled ? '/fixture-avatar-renderer' : '', error: '', status: '', catalog });
    const writes: Settings['avatar'][] = [];
    await page.context().route('**/api/settings', request => request.fulfill({ json: settings }));
    await page.context().route('**/api/avatar', request => request.fulfill({ json: view() }));
    await page.route('**/api/avatar/settings', request => {
      const next = request.request().postDataJSON();
      writes.push(next);
      if (writes.length === 1) return request.fulfill({ status: 503, json: { error: 'Fixture avatar unavailable.' } });
      settings.avatar = next;
      return request.fulfill({ json: view() });
    });
    await page.context().route('**/v1/system/modules', request =>
      request.fulfill({ json: { modules: { voice_duplex: { enabled: true } } } }));
    await page.context().route('**/api/avatar/act', request => request.fulfill({ json: { ok: true } }));
    await page.context().route('**/api/avatar/tools', request => request.fulfill({ json: { ok: true } }));
    await page.context().route('**/fixture-avatar-renderer', request =>
      request.fulfill({ contentType: 'text/html', body: '<p>Fixture avatar renderer</p>' }));
    await page.goto(`/#${route}`);
    const avatar = page.getByRole('region', { name: 'Avatar view', exact: true });
    const toolbar = avatar.getByRole('toolbar', { name: 'Avatar view controls' });
    const settingsButton = toolbar.getByRole('button', { name: 'Configure avatar', exact: true });
    const fallback = avatar.locator('.avatar-empty').getByRole('button', { name: 'Configure avatar', exact: true });
    const enable = avatar.getByRole('button', { name: 'Enable avatar', exact: true });
    await expect(enable).toBeVisible();
    const report = [{ route, frame: '/', state: 'Perform with avatar disabled', controls: await inventoryControls(avatar) }];
    await fallback.click();
    const representation = avatar.getByRole('combobox', { name: 'Avatar representation' });
    await expect(representation.getByRole('option', { name: 'Fixture layout' })).toBeAttached();
    await expect(settingsButton).toHaveAttribute('aria-expanded', 'true');
    await settingsButton.click();
    await expect(representation).toHaveCount(0);
    await settingsButton.click();
    await expect(representation).toBeVisible();
    await settingsButton.click();
    await enable.click();
    await expect(avatar.getByRole('alert')).toContainText('Fixture avatar unavailable.');
    await expect(enable).toBeVisible();
    await avatar.getByRole('button', { name: 'Enable avatar', exact: true }).click();
    await expect(avatar.frameLocator('iframe[title="Avatar renderer"]').getByText('Fixture avatar renderer')).toBeVisible();
    await expect(enable).toHaveCount(0);
    expect(writes.map(write => ({ pack: write.pack, enabled: write.enabled }))).toEqual(Array.from({ length: 2 }, () => ({
      pack: 'fixture-avatar', enabled: true,
    })));
    report.push({ route, frame: '/', state: 'Perform with the fixture renderer active', controls: await inventoryControls(avatar) });
    await settingsButton.click();
    await expect(representation).toBeVisible();
    await settingsButton.click();
    const popOut = toolbar.getByRole('button', { name: 'Pop out the avatar as a display window' });
    await popOut.click();
    await expect(avatar.getByRole('alert')).toContainText('Allow pop-up windows to open this display.');
    const opened = page.waitForEvent('popup');
    await popOut.click();
    const display = await opened;
    try {
      await expect(display).toHaveURL(/surface=display&id=avatar/);
      await expect(display.frameLocator('iframe[title="Avatar renderer"]').getByText('Fixture avatar renderer')).toBeVisible();
      await expect(display.getByRole('button', { name: 'Open the chat' })).toBeVisible();
      await expect(display.getByRole('button', { name: /Pop out the avatar/ })).toHaveCount(0);
      await expect(avatar.getByRole('alert')).toHaveCount(0);
    } finally {
      await display.close();
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
