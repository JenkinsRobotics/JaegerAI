import { expect, inventoryControls, openSettings, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Remote Devices discovers, connects, and removes fixture hosts on ${route} at ${width}px`, async ({ page }, info) => {
    const hosts = [{ alias: 'fixture-existing', hostname: 'existing.example.test', user: 'tester' }];
    const connections: unknown[] = [];
    const removals: string[] = [];
    const unexpected: string[] = [];
    const errors: string[] = [];
    let discoveries = 0;
    let listRequests = 0;
    let releaseRemoval!: () => void;
    const removalGate = new Promise<void>(resolve => { releaseRemoval = resolve; });
    page.on('pageerror', error => errors.push(error.message));

    await page.route(url => url.pathname.includes('/v1/remote/'), async request => {
      const path = new URL(request.request().url()).pathname.split('/v1/remote/')[1];
      const method = request.request().method();
      if (path === 'hosts' && method === 'GET') {
        if (++listRequests === 1) return request.abort('connectionrefused');
        return request.fulfill({ json: { ok: true, hosts } });
      }
      if (path === 'discover' && method === 'GET') {
        if (++discoveries === 2) {
          return request.fulfill({ status: 403, json: { ok: false, error: 'Fixture requires owner access' } });
        }
        if (discoveries === 3) {
          return request.fulfill({ json: {
            ok: true, ssh_config_hosts: [], tailscale: { ok: false, error: 'Fixture Tailscale unavailable', peers: [] },
          } });
        }
        return request.fulfill({ json: {
          ok: true,
          ssh_config_hosts: [{ alias: 'fixture-ssh', hostname: 'ssh.example.test' }],
          tailscale: { ok: true, peers: [{ hostname: 'fixture-tail', dns_name: 'tail.example.test', tailscale_ip: '100.64.0.2', online: true }] },
        } });
      }
      if (path === 'connect' && method === 'POST') {
        const body = request.request().postDataJSON();
        connections.push(body);
        if (connections.length === 1) return request.abort('connectionrefused');
        if (connections.length === 3) {
          return request.fulfill({ status: 404, json: { ok: false, error: 'Fixture SSH probe failed' } });
        }
        const manual = body.target === 'manual.local';
        const registered = manual
          ? { alias: body.alias, hostname: 'manual.local', user: 'tester' }
          : { alias: 'fixture-tail', hostname: '100.64.0.2', user: 'tester' };
        if (!hosts.some(host => host.alias === registered.alias)) hosts.push(registered);
        const connected = connections.length !== 4;
        return request.fulfill({ json: {
          ok: true, registered, connected, ssh_probe: { reachable: connected, error: connected ? undefined : 'Fixture peer offline' },
        } });
      }
      if (method === 'DELETE' && path.startsWith('hosts/')) {
        const alias = path.split('/').at(-1)!;
        removals.push(alias);
        if (removals.length === 1) {
          await removalGate;
          return request.fulfill({ status: 403, json: { ok: false, error: 'Fixture removal denied' } });
        }
        const index = hosts.findIndex(host => host.alias === alias);
        if (index !== -1) hosts.splice(index, 1);
        return request.fulfill({ json: { ok: true, deleted: alias } });
      }
      unexpected.push(`${method} ${path}`);
      return request.abort();
    });

    const panel = await openSettings(page, route, width, 'Remote Devices');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const capture = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const row = (title: string) => panel.getByText(title, { exact: true }).locator('../..');
    const button = (name: string) => panel.getByRole('button', { name, exact: true });
    const discover = button('Discover SSH & Tailscale');
    const connect = button('Connect');
    const target = panel.getByPlaceholder('SSH alias, Tailscale hostname, or IP');
    const alias = panel.getByPlaceholder('Alias (optional)');
    const status = panel.getByRole('status');
    const alert = panel.getByRole('alert');

    await discover.click();
    await expect(status).toContainText('Discovered 2 SSH / Tailscale');
    await expect(row('fixture-ssh')).toContainText('ssh.example.test');
    await expect(row('fixture-tail')).toContainText('100.64.0.2 (online)');
    await expect(alert).toContainText('Could not load registered remote hosts');
    await expect(panel.getByText('No remote hosts registered yet')).toHaveCount(0);
    await capture('page: Remote Devices discovery with registry failure');
    await button('Retry registered hosts').click();
    await expect(row('fixture-existing')).toContainText('tester@existing.example.test');

    await expect(connect).toBeDisabled();
    await target.fill(' manual.local ');
    await alias.fill(' fixture-manual ');
    await capture('page: Remote Devices manual target ready');
    await connect.click();
    await expect(alert).toContainText('Could not connect to manual.local');
    await expect(target).toHaveValue(' manual.local ');
    await expect(alias).toHaveValue(' fixture-manual ');
    await connect.click();
    await expect(status).toContainText('Connected & verified remote host: fixture-manual');
    await expect(target).toHaveValue('');
    await expect(alias).toHaveValue('');
    await expect(row('fixture-manual')).toContainText('tester@manual.local');

    await target.fill('draft.example.test');
    await alias.fill('fixture-draft');
    await button('Connect & Probe fixture-ssh').click();
    await expect(alert).toContainText('Fixture SSH probe failed');
    await button('Connect & Probe fixture-tail').click();
    await expect(alert).toContainText('Registered fixture-tail, but the SSH probe failed. Fixture peer offline');
    await expect(row('fixture-tail').filter({ hasText: 'tester@100.64.0.2' })).toBeVisible();
    await button('Connect & Probe fixture-tail').click();
    await expect(status).toContainText('Connected & verified remote host: fixture-tail');
    await expect(row('fixture-tail').filter({ hasText: 'tester@' })).toBeVisible();
    await expect(target).toHaveValue('draft.example.test');
    await expect(alias).toHaveValue('fixture-draft');
    await capture('page: Remote Devices registered and discovered routes');

    const remove = (name: string) => row(name).getByRole('button', { name: 'Remove ' + name, exact: true });
    try {
      await remove('fixture-existing').click();
      await expect.poll(() => removals.length).toBe(1);
      await expect(discover).toBeDisabled();
      await expect(remove('fixture-manual')).toBeDisabled();
      await capture('page: Remote Devices removal in progress');
    } finally {
      releaseRemoval();
    }
    await expect(alert).toContainText('Fixture removal denied');
    await expect(row('fixture-existing')).toBeVisible();
    for (const name of ['fixture-existing', 'fixture-manual', 'fixture-tail']) {
      await remove(name).click();
      await expect(status).toContainText(`Removed ${name}.`);
      await expect(remove(name)).toHaveCount(0);
    }
    await expect(panel.getByText('No remote hosts registered yet')).toBeVisible();

    await discover.click();
    await expect(alert).toContainText('Fixture requires owner access');
    await expect(row('fixture-ssh')).toHaveCount(0);
    await discover.click();
    await expect(status).toContainText('Discovered 0 SSH / Tailscale');
    await expect(panel.getByText('Fixture Tailscale unavailable')).toBeVisible();
    await capture('page: Remote Devices empty registry and partial discovery');
    expect(connections).toEqual([
      { target: 'manual.local', alias: 'fixture-manual', probe: true },
      { target: 'manual.local', alias: 'fixture-manual', probe: true },
      { target: 'fixture-ssh', probe: true },
      { target: 'tail.example.test', probe: true },
      { target: 'tail.example.test', probe: true },
    ]);
    expect(removals).toEqual(['fixture-existing', 'fixture-existing', 'fixture-manual', 'fixture-tail']);
    expect(unexpected).toEqual([]);
    expect(errors).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
