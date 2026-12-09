import { expect, inventoryControls, nativeFeature, openSettings, selectAuditedOption, test } from './audit-fixture';

for (const route of ['models', 'ai-models', 'ai-models-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`model library and classifier install controls preserve Gateway outcomes on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const catalogue = [
      { id: 'mlx:fixture/metal-a', label: 'Fixture Metal A', description: 'A synthetic compact model', runtime: 'mlx', provider: 'local_mlx', size_gb: 0.5, min_ram_gb: 8, tags: ['compact'] },
      { id: 'gguf:fixture/metal-b', label: 'Fixture Metal B', description: 'A synthetic larger model', runtime: 'gguf', provider: 'local_gguf', size_gb: 1, min_ram_gb: 8, tags: ['larger'] },
    ];
    const routing = { routing_mode: 'jev', jev_cloud_model: 'cloud/fixture', jev_local_model: 'mlx:fixture/ready' };
    const pulls: unknown[] = [], installs: unknown[] = [];
    const assignments: unknown[] = [];
    let upstreamChecks = 0;
    let releasePull!: () => void;
    const pullPending = new Promise<void>(resolve => { releasePull = resolve; });
    const ready = [{ id: 'mlx:fixture/ready', label: 'Fixture installed', provider: 'local_mlx' }];
    const installed = { engine_ready: true, filename: 'fixture-q4.gguf' };
    await page.route('**/v1/models', request => request.fulfill({ json: {
      models: ready, active: ready[0].id, routing, jev_active: true, jev_engine: installed,
      on_device: { mlx_available: true, catalog: catalogue },
    } }));
    await page.route('**/v1/onboarding/status', request => request.fulfill({ json: { completed: true, model_routing: routing } }));
    await page.route('**/v1/models/providers', request => request.fulfill({ json: { providers: [], cloud_catalog: [] } }));
    await page.route('**/v1/routing', request => {
      if (request.request().method() === 'PUT') {
        const patch = request.request().postDataJSON();
        assignments.push(patch);
        Object.assign(routing, patch);
      }
      return request.fulfill({ json: { ok: true, routing } });
    });
    await page.route('**/v1/models/pull', async request => {
      const body = request.request().postDataJSON();
      pulls.push(body);
      if (pulls.length === 1) {
        await pullPending;
        return request.fulfill({ json: { ok: false, error: 'Fixture model pull refused' } });
      }
      ready.push({ id: body.model, label: body.model, provider: body.provider });
      return request.fulfill({ json: { ok: true, model: body.model, action: 'downloaded' } });
    });
    await page.route('**/v1/models/jev/install', request => {
      const body = request.request().postDataJSON();
      installs.push(body);
      if (installs.length === 2) return request.fulfill({ json: { ok: false, error: 'Fixture classifier verification failed' } });
      const filename = body.variant === 'q4_k_m' ? 'fixture-q4.gguf' : 'fixture-q8.gguf';
      return request.fulfill({ json: {
        ok: true, filename, variant: body.variant, sha256: 'a'.repeat(64), warmed: true,
        already_installed: body.variant === 'q4_k_m', status: { engine_ready: true, gguf_name: filename },
      } });
    });
    await page.route('**/v1/models/jev/upstream', request => {
      if (++upstreamChecks === 1) return request.fulfill({ status: 502, json: { ok: false, error: 'Fixture releases unavailable' } });
      return request.fulfill({ json: { ok: true, current_version: 'v.fixture.1', latest_version: 'v.fixture.2', update_available: true } });
    });

    if (route === 'ai-settings-settings') await openSettings(page, route, width, 'Models & JEV');
    else await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const iframe = nativeFeature(page);
    const tabs = iframe.getByRole('tablist', { name: 'Models sections' });
    const tab = (name: string) => tabs.getByRole('tab', { name, exact: true });
    const panel = (name: string) => iframe.getByRole('tabpanel', { name, exact: true });
    const status = iframe.locator('.jg-mh-toast');
    await tab('Library').click();
    const library = panel('Library');
    const root = await library.evaluate(() => location.pathname + location.search);
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const snapshot = async (state: string, target = library) => report.push({ route, frame: root, state, controls: await inventoryControls(target) });
    const onDevice = library.getByRole('button', { name: 'On-Device · Free', exact: true });
    await onDevice.click();
    await expect(onDevice).toHaveAttribute('aria-pressed', 'true');
    const search = library.getByRole('textbox', { name: 'Search models' });
    const pullA = library.getByRole('button', { name: 'Get Fixture Metal A', exact: true });
    const pullB = library.getByRole('button', { name: 'Get Fixture Metal B', exact: true });
    await expect(pullA).toBeVisible();
    const cloud = library.getByRole('button', { name: 'Cloud', exact: true });
    const recommended = library.getByRole('button', { name: 'Recommended', exact: true });
    await cloud.click();
    await expect(cloud).toHaveAttribute('aria-pressed', 'true');
    await expect(pullA).toHaveCount(0);
    await recommended.click();
    await expect(recommended).toHaveAttribute('aria-pressed', 'true');
    await expect(pullA).toBeVisible();
    await onDevice.click();
    await search.fill('larger');
    await expect(pullA).toHaveCount(0);
    await expect(pullB).toBeVisible();
    await search.clear();
    await library.getByRole('button', { name: '+ Custom ID', exact: true }).click();
    const custom = library.getByRole('textbox', { name: 'Custom model ID', exact: true });
    const runtime = library.getByRole('combobox', { name: 'Custom model runtime' });
    const add = library.getByRole('button', { name: 'Add', exact: true });
    await expect(add).toBeDisabled();
    await snapshot('Library custom model initially empty');
    await custom.fill('  fixture/custom  ');
    for (const provider of ['anthropic', 'openai', 'openrouter', 'gemini', 'local_mlx']) {
      await selectAuditedOption(runtime, provider);
      await expect(custom).toHaveValue('  fixture/custom  ');
    }
    await selectAuditedOption(runtime, 'ollama');
    await snapshot('Library with custom model draft');
    try {
      await add.click();
      await expect.poll(() => pulls.length).toBe(1);
      await expect.soft(pullA).toBeDisabled({ timeout: 1500 });
      await expect.soft(pullB).toBeDisabled({ timeout: 1500 });
    } finally {
      releasePull();
    }
    await expect(status).toContainText('Fixture model pull refused', { timeout: 3000 });
    await expect(custom).toHaveValue('  fixture/custom  ');
    await add.click();
    await expect(status).toContainText('Downloaded fixture/custom');
    await expect(custom).toHaveValue('');
    expect(pulls).toEqual(Array.from({ length: 2 }, () => ({ model: 'fixture/custom', provider: 'ollama' })));
    await library.getByRole('button', { name: 'Close Custom', exact: true }).click();
    await library.getByRole('button', { name: 'Use Everyday: custom', exact: true }).click();
    await expect(status).toContainText('Smart Auto will use fixture/custom');
    await library.getByRole('button', { name: 'Set Main: custom', exact: true }).click();
    await expect(status).toContainText('Now using fixture/custom as your Main Model');

    for (const model of catalogue) {
      await library.getByRole('button', { name: `Get ${model.label}`, exact: true }).click();
      await expect(status).toContainText(`Downloaded ${model.label}`);
      await expect(library.getByRole('button', { name: `Set Main: ${model.label}`, exact: true })).toBeEnabled();
    }
    expect(pulls.slice(2)).toEqual(catalogue.map(model => ({ model: model.id, provider: model.provider, label: model.label })));
    await snapshot('Installed on-device models');
    for (const model of catalogue) {
      await library.getByRole('button', { name: `Use Everyday: ${model.label}`, exact: true }).click();
      await expect(status).toContainText(`Smart Auto will use ${model.id}`);
      await library.getByRole('button', { name: `Set Main: ${model.label}`, exact: true }).click();
      await expect(status).toContainText(`Now using ${model.id} as your Main Model`);
    }
    expect(assignments).toEqual([
      { jev_local_model: 'fixture/custom', routing_mode: 'jev' }, { primary: 'fixture/custom' },
      ...catalogue.flatMap(model => [{ jev_local_model: model.id, routing_mode: 'jev' }, { primary: model.id }]),
    ]);

    await tab('Compare').click();
    await expect(panel('Compare')).toBeVisible();
    await tab('Overview').click();
    const overview = panel('Overview');
    await overview.getByRole('button', { name: 'Advanced', exact: true }).click();
    const verify = overview.getByRole('button', { name: 'Verify Fast (4-bit)', exact: true });
    const highPrecision = overview.getByRole('button', { name: 'Install High-Precision (8-bit)', exact: true });
    const checkReleases = overview.getByRole('button', { name: 'Check Upstream Releases', exact: true });
    await snapshot('Advanced model classifier controls', overview);
    await verify.click();
    await expect(status).toContainText('Verified built-in router (fixture-q4.gguf)');
    await highPrecision.click();
    await expect(status).toContainText('Fixture classifier verification failed');
    await highPrecision.click();
    await expect(status).toContainText('Installed fixture-q8.gguf');
    await checkReleases.click();
    await expect(status).toContainText('Fixture releases unavailable');
    await checkReleases.click();
    await expect(status).toContainText('New upstream release v.fixture.2');
    expect(installs).toEqual([{ variant: 'q4_k_m' }, { variant: 'q8_0' }, { variant: 'q8_0' }]);
    expect(upstreamChecks).toBe(2);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
