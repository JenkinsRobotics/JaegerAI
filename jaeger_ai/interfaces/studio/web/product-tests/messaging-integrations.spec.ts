import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';
import type { Connection, Settings } from '../src/types';

for (const route of ['integrations', 'config-integrations']) for (const width of [390, 565, 1440]) {
  test(`messaging approval settings and saved reply retry on ${route} at ${width}px`, async ({ page, context }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings: Settings = await (await page.request.get('/api/settings')).json();
    const transport = route === 'integrations' ? 'telegram' : 'discord';
    const channelLabel = transport === 'telegram' ? 'Allowed chat IDs' : 'Allowed channel IDs';
    const connection: Connection = {
      name: 'fixture-messenger', transport, token_env: 'FIXTURE_BOT_TOKEN', enabled: true, timeout_s: 20,
      url: '', allowed_tools: ['fixture_read'], receive_messages: false,
    };
    settings.integrations = [connection];
    const saves: Connection[][] = [];
    const attempts: unknown[] = [];
    let rejectRetry = true;
    let deliveryStatus = 'uncertain';
    await page.route(url => url.pathname === '/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/integrations**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/presets')) return route.fulfill({ json: [] });
      if (path.endsWith('/save')) {
        const { connections, expected } = request.postDataJSON();
        expect(expected).toEqual(settings.integrations);
        saves.push(connections);
        settings.integrations = connections;
        return route.fulfill({ json: { settings } });
      }
      return route.fulfill({ json: settings.integrations.map(row => ({
        ...row, connected: true, credential_configured: true,
        listener: {
          state: 'Listening', counts: { pending: 1, completed: 2 }, waiting_for: 'Fixture approval',
          deliveries: [{ id: 'fixture-receipt', status: deliveryStatus, purpose: 'reply', error: '', created: 1 }],
        },
      })) });
    });
    await page.route('**/api/work/delivery/retry', route => {
      attempts.push(route.request().postDataJSON());
      if (rejectRetry) return route.fulfill({ status: 503, json: { error: 'Fixture temporarily unavailable' } });
      deliveryStatus = 'pending';
      return route.fulfill({ json: { ok: true } });
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    const table = page.getByRole('table', { name: 'Integrations' });
    await table.getByRole('button', { name: /^fixture-messenger/ }).click();
    const inspector = page.getByRole('complementary', { name: 'Integration details' });
    const messaging = inspector.getByRole('region', { name: 'Messaging' });
    const receive = messaging.getByRole('checkbox', { name: 'Receive messages and reply' });
    const tools = messaging.getByRole('checkbox', { name: 'Allow agent tools after task approval' });
    await expect(tools).toBeHidden();
    await inspector.getByLabel(new RegExp(channelLabel)).fill(' 123, -456, ');
    await messaging.getByLabel(/^Allowed user IDs/).fill(' 789, , 101 ');
    await receive.check();
    await tools.check();
    await messaging.getByRole('checkbox', { name: 'Allow approvals from the initiating chat' }).check();
    await messaging.getByRole('checkbox', { name: 'Send task progress notifications' }).check();
    const report = [{ route, frame: '/', state: 'form: Messaging preferences', controls: await inventoryControls(inspector) }];
    const save = page.getByRole('button', { name: 'Save connections' });
    await save.click();
    await expect(save).toBeDisabled();
    expect(saves[0]).toEqual([{
      ...connection, allowed_channels: ['123', '-456'], allowed_users: ['789', '101'],
      receive_messages: true, remote_tools: true, remote_approvals: true, progress_notifications: true,
      allowed_tools: ['fixture_read', 'send_message'],
    }]);
    await expect(messaging.getByText('Waiting: Fixture approval')).toBeVisible();
    const setup = inspector.getByText('Setup instructions', { exact: true });
    await setup.press('Enter');
    const guide = inspector.getByRole('link', { name: transport === 'telegram' ? 'BotFather' : 'Discord Developer Portal' });
    await expect(guide).toBeVisible();
    await expect(guide).toHaveAttribute('target', '_blank');
    const guideUrl = transport === 'telegram' ? 'https://t.me/BotFather' : 'https://discord.com/developers/applications';
    await expect(guide).toHaveAttribute('href', guideUrl);
    await context.route(guideUrl, route => route.fulfill({ body: 'Fixture setup destination', contentType: 'text/html' }));
    report.push({ route, frame: '/', state: 'disclosure: Connection setup', controls: await inventoryControls(inspector.locator('.connection-setup')) });
    const [popup] = await Promise.all([page.waitForEvent('popup'), guide.click()]);
    await expect(popup.getByText('Fixture setup destination')).toBeVisible();
    await popup.close();
    await setup.press('Enter');
    await expect(guide).toBeHidden();
    const deliveries = messaging.getByText('Recent deliveries (1)', { exact: true });
    await deliveries.press('Enter');
    const acknowledge = messaging.getByRole('checkbox', { name: /I checked the conversation/ });
    const retry = messaging.getByRole('button', { name: 'Retry saved reply' });
    await expect(retry).toBeDisabled();
    await acknowledge.check();
    report.push({ route, frame: '/', state: 'disclosure: Uncertain delivery', controls: await inventoryControls(messaging.locator('details')) });
    await retry.click();
    await expect(messaging.getByRole('alert')).toContainText('Fixture temporarily unavailable');
    await expect(acknowledge).toBeChecked();
    rejectRetry = false;
    await retry.click();
    await expect(messaging.getByText('Retry queued.')).toBeVisible();
    await expect(messaging.getByText('reply · pending')).toBeVisible();
    expect(attempts).toEqual(Array.from({ length: 2 }, () => ({
      id: 'fixture-receipt', acknowledge_duplicate_risk: true,
    })));

    await selectAuditedOption(inspector.getByLabel('Transport'), 'streamable_http');
    await expect(inspector.getByLabel('Credential environment variable')).toHaveValue('');
    await expect(inspector.getByLabel('Replace credential')).toBeHidden();
    await expect(messaging).toBeHidden();
    await inspector.getByLabel('MCP endpoint').fill('https://fixture.example.invalid/mcp');
    await save.click();
    await expect.poll(() => saves.at(-1)?.[0]).toMatchObject({
      transport: 'streamable_http', token_env: '', allowed_channels: [], allowed_users: [],
      receive_messages: false, remote_tools: false, remote_approvals: false, progress_notifications: false,
    });
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
