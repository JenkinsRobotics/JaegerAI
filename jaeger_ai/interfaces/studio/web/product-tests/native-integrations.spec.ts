import { expect, inventoryControls, test } from './audit-fixture';
import type { Connection, Settings } from '../src/types';

const fixtures = [
  {
    name: 'Fixture Home Assistant',
    transport: 'homeassistant',
    edits: {
      'Home Assistant URL': 'https://fixture-home.example.invalid',
      'Allowed entity IDs': 'light.fixture, sensor.fixture',
      'Allowed services': 'light.turn_on, light.turn_off',
    },
    expected: {
      url: 'https://fixture-home.example.invalid',
      allowed_targets: ['light.fixture', 'sensor.fixture'],
      allowed_services: ['light.turn_on', 'light.turn_off'],
    },
  },
  {
    name: 'Fixture fal',
    transport: 'fal',
    edits: { 'Allowed model endpoints': 'fixture/first, fixture/second' },
    expected: { allowed_targets: ['fixture/first', 'fixture/second'] },
  },
  {
    name: 'Fixture Slack',
    transport: 'slack',
    edits: { 'Allowed channel IDs': 'C001, C002' },
    expected: { allowed_channels: ['C001', 'C002'] },
  },
] as const;

for (const route of ['integrations', 'config-integrations']) for (const width of [390, 565, 1440]) {
  test(`each Integration library card opens and adds the matching draft on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    settings.integrations = [];
    const result = await page.request.get('/api/integrations/presets');
    expect(result.ok()).toBe(true);
    const presets: { id: string; title: string }[] = await result.json();
    expect(presets.length).toBeGreaterThan(0);
    await page.route(url => url.pathname === '/api/settings', route => route.fulfill({ json: settings }));
    await page.route(url => url.pathname === '/api/integrations', route => route.fulfill({ json: [] }));
    await page.goto(`/#${route}`);
    const table = page.getByRole('table', { name: 'Integrations' });
    const inspector = page.getByRole('complementary', { name: 'Integration details' });
    const view = page.getByRole('button', { name: 'Integration view' });
    const list = page.getByRole('menuitemradio', { name: 'List view' });
    const card = page.getByRole('menuitemradio', { name: 'Card view' });
    const discard = page.getByRole('button', { name: 'Discard & reload' });
    await view.click();
    await expect(list).toHaveAttribute('aria-checked', 'true');
    await list.click();
    await expect(list).toBeHidden();
    await expect(table).toBeVisible();
    for (const { id, title } of presets) {
      await table.getByRole('button').filter({ has: page.getByText(title, { exact: true }) }).click();
      await expect(inspector.getByRole('heading', { name: title, exact: true })).toBeVisible();
      await inspector.getByRole('button', { name: 'Close integration details' }).click();
      await view.click();
      await card.click();
      await page.getByRole('button', { name: `Add ${title}`, exact: true }).click();
      await expect(inspector.getByLabel('Connection name')).toHaveValue(id);
      await expect(inspector.getByRole('checkbox', { name: 'Enable this connection' })).not.toBeChecked();
      await discard.click();
      await expect(discard).toBeHidden();
      await inspector.getByRole('button', { name: 'Close integration details' }).click();
      await view.click();
      await list.click();
      await expect(table).toBeVisible();
    }
  });

  test(`all Gateway MCP preset buttons select their own preset on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const response = await page.request.get('/v1/mcp/presets');
    expect(response.ok()).toBe(true);
    const { presets }: { presets: { preset_id: string }[] } = await response.json();
    expect(presets.length).toBeGreaterThan(0);
    let servers: { name: string; transport: string; connected: boolean; tools_count: number }[] = [];
    const offlinePreset = presets[0].preset_id;
    const requests: unknown[] = [];
    await page.route('**/v1/mcp/servers**', async route => {
      const request = route.request();
      if (request.method() === 'POST') {
        const body = request.postDataJSON();
        requests.push(body);
        const connected = body.preset !== offlinePreset;
        servers.push({ name: body.preset, transport: 'stdio', connected, tools_count: connected ? 1 : 0 });
      }
      if (request.method() === 'DELETE') {
        const name = decodeURIComponent(new URL(request.url()).pathname.split('/').at(-1)!);
        servers = servers.filter(server => server.name !== name);
      }
      return route.fulfill({ json: { ok: true, servers, presets } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const addons = page.getByRole('region', { name: 'Gateway MCP Add-ons' });
    for (const { preset_id } of presets) {
      const add = addons.getByRole('button', { name: `+ ${preset_id}`, exact: true });
      await add.click();
      const expected = preset_id === offlinePreset
        ? `Installed MCP add-on "${preset_id}". Connection is unavailable.`
        : `Installed and connected MCP add-on "${preset_id}".`;
      await expect(addons.getByRole('status')).toHaveText(expected);
      await expect(add).toBeHidden();
      await addons.getByRole('button', { name: 'Remove', exact: true }).click();
      await expect(add).toBeVisible();
    }
    expect(requests).toEqual(presets.map(({ preset_id }) => ({ preset: preset_id, connect: true })));
  });

  test(`native connector controls save and reload on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    settings.integrations = fixtures.map(({ name, transport }) => ({
      name, transport, url: '', token_env: '', enabled: false, allowed_tools: [], timeout_s: 20,
    }));
    const tests: string[] = [];
    await page.route(url => url.pathname === '/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/integrations**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/presets')) return route.fulfill({ json: [] });
      if (path.endsWith('/save')) {
        const { connections, expected } = request.postDataJSON();
        expect(expected).toEqual(settings.integrations);
        settings.integrations = connections;
        return route.fulfill({ json: { settings } });
      }
      if (path.endsWith('/test')) {
        tests.push(request.postDataJSON().name);
        return route.fulfill({ json: { ok: true, tools: [{ name: 'fixture_read', description: 'Read fixture state' }] } });
      }
      return route.fulfill({ json: settings.integrations.map(row => ({ ...row, connected: tests.includes(row.name) })) });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const table = page.getByRole('table', { name: 'Integrations' });
    const inspector = page.getByRole('complementary', { name: 'Integration details' });
    const save = page.getByRole('button', { name: 'Save connections' });
    const report: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }[] = [];
    const capture = async (state: string) => {
      report.push({ route, frame: '/', state, controls: await inventoryControls(inspector) });
    };
    for (const { name, edits, expected } of fixtures) {
      await table.getByRole('button', { name: new RegExp(`^${name}`) }).click();
      for (const [label, value] of Object.entries(edits)) {
        await inspector.getByLabel(new RegExp(`^${label}`)).fill(value);
      }
      if (name === 'Fixture Home Assistant') {
        await inspector.getByText('Setup instructions', { exact: true }).press('Enter');
        await expect(inspector.getByText(/Enter your Home Assistant server URL/)).toBeVisible();
      }
      await capture(`form: ${name}`);
      await save.click();
      await expect.poll(() => settings.integrations.find(row => row.name === name)).toMatchObject(expected);
      await inspector.getByRole('button', { name: 'Test & discover' }).click();
      await expect(inspector.getByText('Connection tested', { exact: true })).toBeVisible();
      const grant = inspector.getByRole('checkbox', { name: 'Grant fixture_read' });
      await expect(grant).not.toBeChecked();
      await grant.check();
      await inspector.getByRole('checkbox', { name: 'Enable this connection' }).check();
      await capture(`form: ${name} with tool grants`);
      await save.click();
      await expect.poll(() => settings.integrations.find(row => row.name === name)).toMatchObject({
        enabled: true, allowed_tools: ['fixture_read'],
      } satisfies Partial<Connection>);
      await inspector.getByRole('button', { name: 'Close integration details' }).click();
    }

    await page.reload();
    for (const { name, edits } of fixtures) {
      await table.getByRole('button', { name: new RegExp(`^${name}`) }).click();
      for (const [label, value] of Object.entries(edits)) {
        await expect(inspector.getByLabel(new RegExp(`^${label}`))).toHaveValue(value);
      }
      await expect(inspector.getByRole('checkbox', { name: 'Enable this connection' })).toBeChecked();
      await inspector.getByRole('button', { name: 'Close integration details' }).click();
    }
    expect(tests).toEqual(fixtures.map(({ name }) => name));
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
