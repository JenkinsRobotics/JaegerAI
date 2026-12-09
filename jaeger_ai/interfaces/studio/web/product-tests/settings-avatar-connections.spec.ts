import { expect, inventoryControls, nativeFeature, openSettings, test } from './audit-fixture';

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jPfoAAAAASUVORK5CYII=', 'base64');
const asset = { name: 'fixture-avatar.png', format: 'png', sha256: '0'.repeat(64) };

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Embedded Avatar reports failed activation and retries on ${route} at ${width}px`, async ({ page }, info) => {
    let activation = 0;
    let visemes = 0;
    const uploads: unknown[] = [];
    const binds: unknown[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/v1/avatars/assets', request => {
      if (request.request().method() !== 'POST') return request.fulfill({ json: { ok: true, assets: [] } });
      uploads.push(request.request().postDataJSON());
      return request.fulfill({ status: 201, json: { ok: true, asset } });
    });
    await page.route('**/v1/avatars/jaeger', request => {
      if (request.request().method() !== 'PUT') return request.fulfill({ json: { ok: true } });
      binds.push(request.request().postDataJSON());
      activation++;
      if (activation === 1) return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture rejected avatar activation.' } });
      if (activation === 2) return request.fulfill({ json: { ok: true, avatar: { mode: '2d_character', asset_sha: 'old-avatar' } } });
      return request.fulfill({ json: { ok: true, avatar: { mode: '2d_character', asset_sha: asset.sha256 } } });
    });
    await page.route('**/v1/avatars/jaeger/visemes?*', request => {
      visemes++;
      expect(new URL(request.request().url()).searchParams.get('text')).toBeTruthy();
      return request.fulfill({ json: { ok: true, frames: [] } });
    });

    const panel = await openSettings(page, route, width, 'Avatar');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [{ route, frame, state: 'Avatar settings upload and viseme test', controls: await inventoryControls(panel) }];
    const input = panel.getByLabel('Upload avatar VRM, GLB, or portrait image', { exact: true });
    const fixture = { name: asset.name, mimeType: 'image/png', buffer: png };
    await input.setInputFiles(fixture);
    await expect(panel.getByText('Error: Fixture rejected avatar activation.', { exact: true })).toBeVisible({ timeout: 2500 });
    await input.setInputFiles(fixture);
    await expect(panel.getByText('Error: Gateway did not confirm avatar activation.', { exact: true })).toBeVisible();
    await input.setInputFiles(fixture);
    await expect(panel.getByText('Loaded fixture-avatar.png (PNG)', { exact: true })).toBeVisible();
    await panel.getByRole('button', { name: 'Test Kokoro Viseme Sync', exact: true }).click();
    await expect.poll(() => visemes).toBe(1);
    expect(uploads).toEqual(Array.from({ length: 3 }, () => ({
      name: asset.name, data_base64: 'data:image/png;base64,' + png.toString('base64'),
    })));
    expect(binds).toEqual(Array.from({ length: 3 }, () => ({
      asset_sha: asset.sha256, mode: '2d_character', display_name: 'Jaeger',
    })));
    // File assignment is synthetic in Playwright. Count it after the file and binding are both confirmed.
    await input.evaluate(element => element.dispatchEvent(new Event('studio-audit:verified-file-upload', { bubbles: true })));
    expect(errors).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Embedded Settings opens its connection controls on ${route} at ${width}px`, async ({ page }, info) => {
    await page.route('**/v1/mcp/servers', request => request.fulfill({ json: { ok: true, servers: [] } }));
    const connections = await openSettings(page, route, width, 'Connections (MCP)');
    const frame = await connections.evaluate(() => location.pathname + location.search);
    const report = [{ route, frame, state: 'Connections category link', controls: await inventoryControls(connections) }];
    await connections.getByRole('button', { name: 'Manage connections', exact: true }).click();
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const integration = nativeFeature(page).getByRole('heading', { name: 'Integrations & MCP Servers', exact: true });
    await expect(integration).toBeVisible();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'ai-integrations');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
