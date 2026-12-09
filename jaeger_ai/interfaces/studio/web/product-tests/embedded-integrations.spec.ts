import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const route of ['ai-integrations', 'ai-integrations-settings']) for (const width of [390, 565, 1440]) {
  test(`embedded Integrations recovers from failed actions on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const requests: unknown[] = [];
    const removeRequests: string[] = [];
    const browserErrors: string[] = [];
    const endpoint = 'https://fixture.example.invalid/mcp';
    let appleHome = { homeclaw_installed: false, mcp_connected: false, homekit_tools_count: 0 };
    let servers: { name: string; transport: string; connected: boolean; tools_count: number }[] = [];
    let reloadOffline = true;
    let customOffline = true;
    let removeOffline = true;
    const presetAttempts = new Set<string>();
    const removeAttempts = new Set<string>();
    page.on('pageerror', error => browserErrors.push(error.message));
    await page.route(url => /\/v1\/integrations\/apple-home\/(?:status|setup)$/.test(url.pathname), route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: appleHome });
      const { action } = route.request().postDataJSON();
      requests.push({ action });
      if (action === 'install') appleHome = { ...appleHome, homeclaw_installed: true };
      if (action === 'connect' && appleHome.homeclaw_installed) appleHome = { ...appleHome, mcp_connected: true, homekit_tools_count: 2 };
      if (action === 'disable') appleHome = { ...appleHome, mcp_connected: false };
      return route.fulfill({ json: { status: appleHome, message: `Fixture Apple Home ${action}` } });
    });
    await page.route(url => /\/v1\/mcp\/(?:reload|servers(?:\/[^/]+)?)$/.test(url.pathname), route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/reload') && reloadOffline) return route.abort('connectionrefused');
      if (path.endsWith('/servers') && request.method() === 'POST') {
        const body = request.postDataJSON();
        requests.push(body);
        if (body.preset && !presetAttempts.has(body.preset)) {
          presetAttempts.add(body.preset);
          return route.fulfill({ json: body.preset === 'aether_studio' ? { ok: true } : { ok: true, servers } });
        }
        if (body.name && customOffline) return route.fulfill({ status: 503, json: { error: 'Fixture custom endpoint unavailable' } });
        servers.push({ name: body.preset || body.name, transport: body.transport || 'stdio', connected: true, tools_count: 1 });
      }
      if (request.method() === 'DELETE') {
        const name = decodeURIComponent(path.split('/').at(-1)!);
        removeRequests.push(name);
        if (name !== 'fixture-custom' && !removeAttempts.has(name)) {
          removeAttempts.add(name);
          return route.fulfill({ json: { ok: true, servers } });
        }
        if (removeOffline) return route.fulfill({ status: 503, json: { error: 'Fixture remove unavailable' } });
        servers = servers.filter(server => server.name !== name);
      }
      return route.fulfill({ json: { servers } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const embedded = nativeFeature(page);
    const body = embedded.locator('.jg-workspace-page');
    const frame = await body.evaluate(() => location.pathname + location.search);
    const button = (name: string) => embedded.getByRole('button', { name, exact: true });
    const notice = embedded.locator('.jg-status-banner');
    const report = [{ route, frame, state: 'page: Embedded Integrations', controls: await inventoryControls(body) }];
    await button('Hot-Reload').click();
    await expect(notice).toHaveText('Gateway unreachable.');
    await expect(button('Hot-Reload')).toBeEnabled();
    reloadOffline = false;
    await button('Hot-Reload').click();
    await expect(notice).toHaveText('Hot-reloaded MCP servers.');

    await embedded.getByLabel('Aether Studio MCP URL').fill(endpoint);
    await embedded.getByLabel('Aether Studio Bearer Token').fill('fixture-token');
    await button('Connect Aether Studio').click();
    await expect(notice).toHaveText('Gateway did not confirm the MCP server change.', { timeout: 2500 });
    await expect(embedded.getByLabel('Aether Studio Bearer Token')).toHaveValue('fixture-token');
    await button('Connect Aether Studio').click();
    await expect(notice).toHaveText('Saved Aether Studio MCP preset.');
    await expect(embedded.getByLabel('Aether Studio Bearer Token')).toHaveValue('');
    await button('Connect REA').click();
    await expect(notice).toHaveText('Gateway did not confirm the MCP server change.');
    await expect(button('Remove aether_studio')).toBeVisible();
    await button('Connect REA').click();
    await expect(notice).toHaveText('Saved REA MCP preset.');

    await button('Check & Connect').click();
    await expect(notice).toHaveText('Fixture Apple Home connect');
    await button('Install HomeClaw (App Store)').click();
    await expect(notice).toHaveText('Fixture Apple Home install');
    await expect(button('Enable & Connect Apple Home')).toBeVisible();
    report.push({ route, frame, state: 'page: Apple Home installed', controls: await inventoryControls(body) });
    await button('Enable & Connect Apple Home').click();
    await expect(button('Reconnect')).toBeVisible();
    report.push({ route, frame, state: 'page: Apple Home connected', controls: await inventoryControls(body) });
    await button('Reconnect').click();
    await expect(notice).toHaveText('Fixture Apple Home connect');
    await button('Disable Addon').click();
    await expect(button('Enable & Connect Apple Home')).toBeVisible();

    const customName = embedded.getByPlaceholder('Name (e.g. aether_studio)');
    const customUrl = embedded.getByPlaceholder('HTTP MCP URL');
    await customName.fill('fixture-custom');
    await customUrl.fill(endpoint);
    await button('+ Connect').click();
    await expect(notice).toHaveText('Fixture custom endpoint unavailable');
    await expect(customName).toHaveValue('fixture-custom');
    customOffline = false;
    await button('+ Connect').click();
    const row = embedded.locator('.jg-list-row').filter({ hasText: 'fixture-custom' });
    await expect(row).toContainText('Connected (1)');
    await expect(customName).toHaveValue('');
    const remove = row.getByRole('button', { name: /Remove/ });
    await remove.click();
    await expect(notice).toHaveText('Fixture remove unavailable');
    await expect(row).toBeVisible();
    removeOffline = false;
    await remove.click();
    await expect(row).toBeHidden();
    report.push({ route, frame, state: 'Both MCP presets are configured', controls: await inventoryControls(body) });
    for (const preset of ['aether_studio', 'rea']) {
      const removePreset = button(`Remove ${preset}`);
      await removePreset.click();
      await expect(notice).toHaveText('Gateway did not confirm the MCP server change.');
      await expect(removePreset).toBeVisible();
      await removePreset.click();
      await expect(notice).toHaveText(`Removed MCP server "${preset}".`);
      await expect(removePreset).toBeHidden();
    }
    expect(removeRequests).toEqual(['fixture-custom', 'fixture-custom', 'aether_studio', 'aether_studio', 'rea', 'rea']);
    expect(requests).toContainEqual({ preset: 'aether_studio', url: endpoint, bearer_token: 'fixture-token', connect: true });
    expect(requests).toContainEqual({ preset: 'rea', connect: true });
    expect(requests.filter(value => value && typeof value === 'object' && 'action' in value)).toEqual(
      ['connect', 'install', 'connect', 'connect', 'disable'].map(action => ({ action })),
    );
    expect(browserErrors).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
