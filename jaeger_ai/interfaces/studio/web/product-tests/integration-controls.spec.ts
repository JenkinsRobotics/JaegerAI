import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const route of ['integrations', 'config-integrations']) for (const width of [390, 565, 1440]) {
  test(`Gateway MCP add-ons exercise preset, custom, OAuth and removal controls on ${route} at ${width}px`, async ({ page, context, baseURL }, info) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      const schedule = window.setTimeout.bind(window);
      window.setTimeout = (handler, delay, ...args) =>
        schedule(handler, delay === 2000 && !sessionStorage.getItem('audit-normal-oauth-timers') ? 5 : delay, ...args);
    });
    const endpoint = 'https://mcp.example.invalid/api';
    const authorizationUrl = new URL('/__audit-oauth-provider', baseURL).href;
    const oauthServer = { name: 'audit-http', url: endpoint, transport: 'streamable_http', connected: true, tools_count: 1, oauth: { scope: 'audit:read', has_refresh_token: true } };
    const customServer = { name: 'audit-command', transport: 'stdio', connected: true, tools_count: 2 };
    const presets = [{ preset_id: 'audit-preset' }];
    let servers: Record<string, unknown>[] = [];
    let oauthResult = 'pending';
    let oauthPolls = 0;
    let openBrowser = true;
    let refusePreset = true;
    let refuseRemoval = true;
    let refuseCustom = true;
    const requests: { path: string; method: string; body: unknown }[] = [];
    await context.route(authorizationUrl, route => route.fulfill({ body: 'Fixture provider', contentType: 'text/html' }));
    await page.route('**/v1/mcp/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const method = request.method();
      const body = request.postDataJSON();
      if (method !== 'GET') requests.push({ path, method, body });
      if (path === '/v1/mcp/oauth/status') {
        oauthPolls++;
        if (oauthResult === 'completed') servers = [oauthServer, ...servers.filter(server => server.name !== oauthServer.name)];
        await route.fulfill({ json: { flow: { status: oauthResult }, servers } });
        return;
      }
      if (path === '/v1/mcp/oauth/start') {
        await route.fulfill({ json: { ok: true, flow_id: 'audit-oauth-flow', browser_opened: openBrowser, authorization_url: authorizationUrl } });
        return;
      }
      if (path === '/v1/mcp/servers' && method === 'POST') {
        if (body.preset && refusePreset) {
          refusePreset = false;
          return route.fulfill({ json: { ok: true } });
        }
        if (body.name === 'audit-sse' && refuseCustom) {
          refuseCustom = false;
          return route.fulfill({ json: { ok: true, servers } });
        }
        servers.push(body.preset ? { name: body.preset, transport: 'stdio', connected: true, tools_count: 3 }
          : body.name === customServer.name ? customServer : { name: 'audit-sse', url: endpoint, transport: 'sse', connected: true, tools_count: 4 });
      }
      if (method === 'DELETE') {
        if (refuseRemoval) {
          refuseRemoval = false;
          return route.fulfill({ json: { ok: true, servers } });
        }
        servers = servers.filter(server => server.name !== path.split('/').at(-1));
      }
      await route.fulfill({ json: { ok: true, servers, presets } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const addons = page.getByRole('region', { name: 'Gateway MCP Add-ons' });
    const button = (name: string) => addons.getByRole('button', { name, exact: true });
    const field = (name: string) => addons.getByLabel(name, { exact: true });
    const status = addons.getByRole('status');
    const report: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }[] = [];
    const capture = async (state: string) => {
      report.push({ route, frame: '/', state, controls: await inventoryControls(addons) });
    };
    await expect(button('+ audit-preset')).toBeVisible();
    await capture('region: Available MCP presets');

    await button('Reload all MCP').click();
    await expect(status).toContainText('MCP add-ons reloaded');
    await button('+ audit-preset').click();
    await expect(status).toHaveText('Gateway did not confirm the MCP add-on change.', { timeout: 2500 });
    await button('+ audit-preset').click();
    await expect(status).toHaveText('Installed and connected MCP add-on "audit-preset".');
    await expect(button('+ audit-preset')).toBeHidden();
    await capture('region: Installed MCP preset');
    await button('Remove').click();
    await expect(status).toHaveText('Gateway did not confirm the MCP add-on change.');
    await expect(button('Remove')).toBeVisible();
    await button('Remove').click();
    await expect(status).toHaveText('Removed MCP add-on "audit-preset".');
    await expect(button('+ audit-preset')).toBeVisible();

    await button('+ Add custom MCP').click();
    await expect(button('Connect with OAuth')).toBeDisabled();
    await button('Close custom form').click();
    await expect(field('MCP add-on name')).toBeHidden();
    await button('+ Add custom MCP').click();
    await field('MCP add-on name').fill('audit-http');
    await field('MCP server URL').fill(endpoint);
    await field('MCP OAuth scopes').fill('audit:read');
    await capture('form: MCP OAuth server');
    await button('Connect with OAuth').click();
    await expect.poll(() => oauthPolls, { timeout: 60_000 }).toBe(151);
    await expect(button('Connect with OAuth')).toBeEnabled();
    await expect(status).toHaveText('OAuth authorization timed out for "audit-http". Try connecting again.');
    await page.evaluate(() => sessionStorage.setItem('audit-normal-oauth-timers', '1'));
    openBrowser = false;
    await button('Connect with OAuth').click();
    await expect(status).toHaveText('Could not open browser authorization for "audit-http".');
    const popupOpened = page.waitForEvent('popup');
    const manualLink = addons.getByRole('link', { name: 'Open authorization in a new tab' });
    await expect(manualLink).toHaveAttribute('href', authorizationUrl);
    await capture('form: Manual MCP authorization');
    await manualLink.click();
    const popup = await popupOpened;
    await expect(popup.getByText('Fixture provider')).toBeVisible();
    await popup.close();
    oauthResult = 'completed';
    await expect(status).toHaveText('OAuth connected "audit-http" with automatic token refresh.');
    await expect(manualLink).toBeHidden();
    await expect(field('MCP add-on name')).toBeHidden();
    await capture('region: OAuth MCP server');
    openBrowser = true;
    await button('Re-auth OAuth').click();
    await expect(status).toHaveText('OAuth connected "audit-http" with automatic token refresh.');
    await button('Refresh token').click();
    await expect(status).toHaveText('Refreshed OAuth token and reconnected "audit-http".');
    await button('Remove').click();
    await expect(status).toHaveText('Removed MCP add-on "audit-http".');

    await button('+ Add custom MCP').click();
    await expect(field('MCP add-on name')).toHaveValue('');
    await expect(field('MCP OAuth scopes')).toHaveValue('');
    await field('MCP add-on name').fill('audit-sse');
    await selectAuditedOption(field('MCP transport'), 'sse');
    await field('MCP server URL').fill(endpoint);
    await field('MCP bearer token').fill('fixture-only-token');
    await capture('form: MCP SSE server');
    await button('Save & connect add-on').click();
    await expect(status).toHaveText('Gateway did not confirm the MCP add-on change.');
    await expect(field('MCP server URL')).toHaveValue(endpoint);
    await expect(field('MCP bearer token')).toHaveValue('fixture-only-token');
    await button('Save & connect add-on').click();
    await expect(status).toHaveText('Saved MCP add-on "audit-sse".');
    oauthResult = 'expired';
    await button('OAuth Connect').click();
    await expect(status).toHaveText('OAuth authorization expired for "audit-sse".');
    await button('Remove').click();
    await expect(status).toHaveText('Removed MCP add-on "audit-sse".');
    await button('+ Add custom MCP').click();
    await selectAuditedOption(field('MCP transport'), 'stdio');
    await field('MCP add-on name').fill('audit-command');
    await field('MCP command').fill('fixture-command');
    await field('MCP arguments').fill('--name audit');
    await expect(button('Connect with OAuth')).toBeHidden();
    await capture('form: Local MCP command');
    await button('Save & connect add-on').click();
    await expect(status).toHaveText('Saved MCP add-on "audit-command".');
    await expect(addons.getByText('Connected · 2 tools')).toBeVisible();
    expect(requests).toEqual([
      { path: '/v1/mcp/reload', method: 'POST', body: null },
      ...Array.from({ length: 2 }, () => ({ path: '/v1/mcp/servers', method: 'POST', body: { preset: 'audit-preset', connect: true } })),
      ...Array.from({ length: 2 }, () => ({ path: '/v1/mcp/servers/audit-preset', method: 'DELETE', body: null })),
      ...Array.from({ length: 3 }, () => ({ path: '/v1/mcp/oauth/start', method: 'POST', body: { name: 'audit-http', url: endpoint, scope: 'audit:read', open_browser: true } })),
      { path: '/v1/mcp/oauth/refresh', method: 'POST', body: { name: 'audit-http' } },
      { path: '/v1/mcp/servers/audit-http', method: 'DELETE', body: null },
      ...Array.from({ length: 2 }, () => ({ path: '/v1/mcp/servers', method: 'POST', body: { name: 'audit-sse', transport: 'sse', connect: true, url: endpoint, bearer_token: 'fixture-only-token' } })),
      { path: '/v1/mcp/oauth/start', method: 'POST', body: { name: 'audit-sse', url: endpoint, scope: '', open_browser: true } },
      { path: '/v1/mcp/servers/audit-sse', method: 'DELETE', body: null },
      { path: '/v1/mcp/servers', method: 'POST', body: { name: 'audit-command', transport: 'stdio', connect: true, command: 'fixture-command', args: ['--name', 'audit'] } },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const route of ['integrations', 'config-integrations']) for (const width of [390, 565, 1440]) {
  test(`Integration library filters, edits, validates and discards a fixture connection on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const storedSettings = await (await page.request.get('/api/settings')).json();
    storedSettings.integrations = [];
    const remotePreset = { id: 'audit-remote', title: 'Audit Remote', description: 'Synthetic integration', transport: 'streamable_http' };
    let tested = false;
    let discovered = false;
    const saves: { connections: Record<string, unknown>[]; expected: unknown[] }[] = [];
    const credentials: unknown[] = [];
    await page.route('**/api/settings', route => route.fulfill({ json: storedSettings }));
    await page.route('**/api/credentials', route => {
      credentials.push(route.request().postDataJSON());
      return route.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/integrations**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/presets')) {
        await route.fulfill({ json: [remotePreset] });
      } else if (path.endsWith('/save')) {
        const save = request.postDataJSON();
        saves.push(save);
        storedSettings.integrations = save.connections;
        await route.fulfill({ json: { settings: storedSettings } });
      } else if (path.endsWith('/test')) {
        expect(request.postDataJSON()).toEqual({ name: 'audit-library' });
        tested = true;
        await route.fulfill({ json: discovered ? { ok: true, tools: [{ name: 'audit_read', description: 'Fixture tool' }] } : { ok: false, error: 'Fixture connection rejected' } });
      } else {
        await route.fulfill({ json: storedSettings.integrations.map((connection: object) => ({
          ...connection, connected: discovered, error: tested && !discovered ? 'Fixture connection rejected' : undefined,
        })) });
      }
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const button = (name: string) => page.getByRole('button', { name, exact: true });
    const inspector = page.getByRole('complementary', { name: 'Integration details' });
    const inside = (name: string) => inspector.getByRole('button', { name, exact: true });
    const table = page.getByRole('table', { name: 'Integrations', exact: true });
    const search = page.getByRole('searchbox', { name: 'Search integrations' });
    await expect(button('Save connections')).toBeDisabled();
    await button('Configured').click();
    await expect(page.getByText('No integrations match.')).toBeVisible();
    await button('Available').click();
    await expect(table.getByRole('row', { name: /^Audit Remote/ })).toBeVisible();
    await search.fill('missing integration');
    await expect(page.getByText('No integrations match.')).toBeVisible();
    await search.clear();
    await button('Integration view').click();
    await page.getByRole('menuitemradio', { name: 'Card view' }).click();
    await expect(table).toBeHidden();
    await page.getByRole('button', { name: /^Audit Remote/ }).click();
    await expect(inspector.getByText('Available to configure')).toBeVisible();
    await inside('Close integration details').click();
    await expect(inspector).toBeHidden();
    await button('Details').click();
    await expect(inspector.getByRole('heading', { name: 'Audit Remote' })).toBeVisible();
    await inside('Add connection').click();
    await expect(inspector.getByText('Unsaved changes')).toBeVisible();
    await expect(inside('Test & discover')).toBeDisabled();
    await expect(inspector.getByRole('checkbox', { name: 'Enable this connection' })).not.toBeChecked();

    await inspector.getByLabel('Connection name').fill('audit-library');
    await selectAuditedOption(inspector.getByLabel('Transport'), 'stdio');
    await inspector.getByLabel('Executable').fill('fixture-command');
    await inspector.getByLabel('Arguments (one per line)').fill('--mode\naudit');
    await expect(inside('Start & test command')).toBeDisabled();
    await selectAuditedOption(inspector.getByLabel('Transport'), 'streamable_http');
    await inspector.getByLabel('MCP endpoint').fill('https://mcp.example.invalid/api');
    await inspector.getByLabel('Credential environment variable').fill('JAEGER_AUDIT_MCP_TOKEN');
    await expect(inside('Store credential')).toBeDisabled();
    await inspector.getByLabel('Replace credential').fill('fixture-only-token');
    await inside('Store credential').click();
    await expect(inspector.getByRole('status')).toContainText('Credential stored');
    await expect(inspector.getByLabel('Replace credential')).toHaveValue('');
    await inspector.getByLabel('Granted tool names (comma-separated)').fill('fixture_existing');
    await inspector.getByLabel('Request timeout (seconds)').fill('15');
    await button('Save connections').click();
    await expect(inside('Test & discover')).toBeEnabled();
    await inside('Test & discover').click();
    await expect(inspector.getByRole('alert')).toHaveText('Fixture connection rejected');
    discovered = true;
    await inside('Test & discover').click();
    await expect(inspector.getByText('Connection tested')).toBeVisible();
    await inspector.getByRole('checkbox', { name: 'Grant audit_read' }).check();
    await inspector.getByRole('checkbox', { name: 'Enable this connection' }).check();
    await button('Save connections').click();
    await expect(button('Save connections')).toBeDisabled();
    expect(saves).toHaveLength(2);
    expect(saves[0].expected).toEqual([]);
    expect(saves[0].connections[0]).toMatchObject({ name: 'audit-library', transport: 'streamable_http', command: '', args: [], enabled: false, timeout_s: 15, allowed_tools: ['fixture_existing'] });
    expect(saves[1].expected).toEqual(saves[0].connections);
    expect(saves[1].connections[0]).toMatchObject({ enabled: true, allowed_tools: ['fixture_existing', 'audit_read'] });
    expect(credentials).toEqual([{ name: 'JAEGER_AUDIT_MCP_TOKEN', value: 'fixture-only-token' }]);

    await button('Integration view').click();
    await page.getByRole('menuitemradio', { name: 'List view' }).click();
    await button('Configured').click();
    await inside('Close integration details').click();
    const configuredRow = table.getByRole('row', { name: /audit-library/ });
    if (width <= 600) {
      await expect(button('Configure audit-library')).toBeHidden();
      await configuredRow.getByRole('button', { name: /^audit-library/ }).click();
    } else {
      await button('Configure audit-library').click();
    }
    await inside('Remove').click();
    await expect(page.getByText('No integrations match.')).toBeVisible();
    await button('Discard & reload').click();
    await expect(table.getByRole('row', { name: /audit-library/ })).toBeVisible();
    await button('All').click();
    await expect(table.getByRole('row', { name: /^Audit Remote/ })).toBeVisible();
  });
}
