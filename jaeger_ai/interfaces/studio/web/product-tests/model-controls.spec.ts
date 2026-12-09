import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
});

test('Models settles after loading and refresh sends one catalogue request', async ({ page }) => {
  let reads = 0;
  await page.route('**/v1/models', route => {
    reads++;
    return route.fulfill({ json: { models: [{ id: 'local/audit-only' }], active: 'local/audit-only', routing: {} } });
  });
  await page.route('**/v1/models/providers', route => route.fulfill({ json: { providers: [] } }));
  await page.goto('/#models');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const iframe = nativeFeature(page);
  const reload = iframe.getByRole('button', { name: 'Refresh models' });
  await expect.poll(() => reads).toBeGreaterThan(0);
  await expect(reload).toBeVisible();
  await new Promise(resolve => setTimeout(resolve, 500));
  const initial = reads;
  // Monitor idle traffic long enough to distinguish a single load from a render loop.
  await new Promise(resolve => setTimeout(resolve, 500));
  expect(reads - initial).toBe(0);
  await expect(reload).toBeEnabled();
  await reload.click();
  await expect.poll(() => reads - initial).toBe(1);
  await expect(reload).toBeEnabled();
  await new Promise(resolve => setTimeout(resolve, 500));
  expect(reads - initial).toBe(1);
});

test('model sections support keyboard navigation and expose the active panel', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#models');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const iframe = nativeFeature(page);
  const tabs = iframe.getByRole('tablist', { name: 'Models sections' });
  const overview = tabs.getByRole('tab', { name: 'Overview' });
  await expect(overview).toBeVisible();
  await overview.focus();
  for (const [key, name] of [
    ['ArrowRight', 'Library'], ['ArrowRight', 'Connections'], ['End', 'Compare'],
    ['ArrowRight', 'Overview'], ['ArrowLeft', 'Compare'], ['Home', 'Overview'],
  ]) {
    await page.keyboard.press(key);
    const tab = tabs.getByRole('tab', { name, exact: true });
    await expect(tab).toBeFocused({ timeout: 2500 });
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.locator('[tabindex="0"]')).toHaveCount(1);
    await expect(iframe.getByRole('tabpanel', { name, exact: true })).toBeVisible();
  }
});

test('model comparison and private routing render synthetic Gateway results', async ({ page }) => {
  const models = [
    { id: 'local/audit-test', label: 'Audit Local', provider: 'local_mlx' },
    { id: 'cloud/audit-test', label: 'Audit Cloud', provider: 'openai', is_cloud: true },
  ];
  await page.route('**/v1/models', route => route.fulfill({ json: {
    models, active: models[0].id, routing: { fallback: models[1].id },
  } }));
  await page.route('**/v1/models/providers', route => route.fulfill({ json: { providers: [], cloud_catalog: [] } }));
  let comparison: unknown;
  await page.route('**/v1/models/roundtable', route => {
    comparison = route.request().postDataJSON();
    return route.fulfill({ json: {
      responses: [{ name: 'Local test', content: 'Synthetic comparison result.', latency_ms: 12 }],
      consensus: 'Synthetic consensus.',
    } });
  });
  let quality: unknown;
  await page.route('**/v1/models/eval', route => {
    quality = route.request().postDataJSON();
    return route.fulfill({ json: { cards: [{ model_id: models[0].id, overall_score_pct: 93, passed_checks: 9, total_checks: 10 }] } });
  });
  let decision: unknown;
  await page.route('**/v1/models/decide', route => {
    decision = route.request().postDataJSON();
    return route.fulfill({ json: {
      ok: true, chosen_model: models[0].id,
      decision: { target: 'local', confidence: 0.98, reason: 'Synthetic private route.', latency_ms: 12, scorer_mode: 'fixture' },
    } });
  });
  await page.goto('/#ai-models');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const iframe = nativeFeature(page);
  await iframe.getByRole('tab', { name: 'Compare', exact: true }).click();
  const prompt = iframe.getByPlaceholder('Write a prompt to compare…');
  const compare = iframe.getByRole('button', { name: 'Compare', exact: true });
  await expect(iframe.getByText('2 selected')).toBeVisible();
  await prompt.fill('  Synthetic model comparison.  ');
  await compare.click();
  await expect(iframe.getByText('Synthetic comparison result.')).toBeVisible();
  await expect(iframe.getByText('Synthetic consensus.')).toBeVisible();
  expect(comparison).toMatchObject({ prompt: 'Synthetic model comparison.', models: models.map(model => model.id), consensus: true });
  const consensus = iframe.getByRole('checkbox', { name: 'Summarize consensus' });
  await consensus.press('Space');
  await expect(consensus).not.toBeChecked();
  await compare.click();
  await expect.poll(() => comparison).toMatchObject({ consensus: false });
  await iframe.getByRole('button', { name: 'Quality Check' }).click();
  await expect(iframe.getByText('93%')).toBeVisible();
  expect(quality).toEqual({ models: models.map(model => model.id), live: true });

  await iframe.getByRole('button', { name: 'Test Smart Auto Router' }).click();
  const route = iframe.getByRole('button', { name: 'Test Route' });
  const sample = iframe.getByPlaceholder('Type any sample message…');
  await sample.fill('');
  await expect(route).toBeDisabled();
  await sample.fill('Synthetic private text.');
  const sensitive = iframe.getByRole('checkbox', { name: 'Mark as Private / Sensitive' });
  await sensitive.press('Space');
  await expect(sensitive).toBeChecked();
  await expect(sensitive.locator('..').locator('.jg-mh-switch-track')).toHaveCSS('outline-style', 'solid');
  await route.click();
  await expect(iframe.getByText('Synthetic private route.')).toBeVisible();
  expect(decision).toMatchObject({ prompt: 'Synthetic private text.', sensitive: true, complexity: 'auto' });
});

for (const route of ['models', 'ai-models', 'ai-models-settings']) for (const width of [390, 565, 1440]) {
  test(`model Library opens the selected provider on ${route} at ${width}px`, async ({ page }, info) => {
    const first = { id: 'openai', name: 'First test provider', kind: 'cloud', base_url_env: 'AUDIT_FIRST', base_url: 'https://first.example.invalid' };
    const second = { id: 'anthropic', name: 'Second test provider', kind: 'cloud', base_url_env: 'AUDIT_SECOND',
      default_base_url: 'https://second.example.invalid', api_key_env: 'AUDIT_KEY' };
    await page.route('**/v1/models', route => route.fulfill({ json: { models: [] } }));
    await page.route('**/v1/models/providers', route => route.fulfill({ json: {
      providers: [first, second],
      cloud_catalog: [{ id: 'audit/synthetic', provider: second.id, label: 'Audit cloud model' }],
    } }));
    let saved: unknown;
    await page.route('**/v1/models/providers/anthropic', route => {
      saved = route.request().postDataJSON();
      return route.fulfill({ json: { ok: true } });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const panel = (name: string) => frame.getByRole('tabpanel', { name, exact: true });
    const firstRow = frame.locator('.jg-mh-grouped-row').filter({ hasText: first.name });
    const endpoint = frame.getByLabel('Endpoint URL (Optional)');
    await frame.getByRole('tab', { name: 'Connections' }).click();
    await firstRow.getByRole('button', { name: 'Set Up' }).click();
    await endpoint.fill('https://discarded-draft.example.invalid');
    const framePath = await panel('Connections').evaluate(() => location.pathname + location.search);
    const report = [{ route, frame: framePath, state: 'form: Model provider connection', controls: await inventoryControls(panel('Connections')) }];
    await firstRow.getByRole('button', { name: 'Cancel' }).click();
    await expect(endpoint).toHaveCount(0);
    await expect(firstRow.getByRole('button', { name: 'Set Up' })).toBeVisible();
    await panel('Connections').getByRole('button', { name: 'Browse Models' }).click();
    const library = panel('Library');
    const filters = library.getByRole('group', { name: 'Library filter' });
    await filters.getByRole('button', { name: /^On-Device/ }).click();
    await expect(library.getByText('Audit cloud model')).toHaveCount(0);
    await filters.getByRole('button', { name: /^Cloud/ }).click();
    await expect(library.getByText('Audit cloud model')).toBeVisible();
    await filters.getByRole('button', { name: 'Recommended' }).click();
    const search = library.getByRole('textbox', { name: 'Search models' });
    await search.fill('does not match');
    await expect(library.getByText('Audit cloud model')).toHaveCount(0);
    await search.fill('audit cloud');
    await library.getByRole('button', { name: 'Connect provider for Audit cloud model', exact: true }).click();
    await expect(panel('Connections')).toBeVisible();
    await expect(endpoint).toHaveValue(second.default_base_url, { timeout: 2500 });
    await frame.getByLabel('API Key', { exact: true }).fill('fixture-key');
    await frame.getByRole('button', { name: 'Save Connection' }).click();
    await expect(frame.getByText('Connected anthropic securely.')).toBeVisible();
    expect(saved).toEqual({ clear_api_key: false, api_key: 'fixture-key', base_url: second.default_base_url });
    await frame.getByRole('button', { name: 'Dismiss', exact: true }).click();
    await expect(frame.getByText('Connected anthropic securely.')).toHaveCount(0);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('disconnecting a provider leaves an unrelated endpoint draft alone', async ({ page }) => {
  const providers = [
    { id: 'openai', name: 'First test provider', kind: 'cloud', base_url_env: 'AUDIT_FIRST',
      configured: true, has_api_key: true, api_key_masked: '••••1234' },
    { id: 'anthropic', name: 'Second test provider', kind: 'cloud', base_url_env: 'AUDIT_SECOND' },
  ];
  await page.route('**/v1/models', route => route.fulfill({ json: { models: [] } }));
  await page.route('**/v1/models/providers', route => route.fulfill({ json: { providers } }));
  let removed: unknown;
  await page.route('**/v1/models/providers/openai', route => {
    removed = route.request().postDataJSON();
    Object.assign(providers[0], { configured: false, has_api_key: false });
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto('/#models');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await frame.getByRole('tab', { name: 'Connections' }).click();
  const first = frame.locator('.jg-mh-grouped-row').filter({ hasText: providers[0].name });
  const second = frame.locator('.jg-mh-grouped-row').filter({ hasText: providers[1].name });
  await expect(first.getByText('Key saved (••••1234)')).toBeVisible();
  await second.getByRole('button', { name: 'Set Up' }).click();
  const endpoint = second.getByLabel('Endpoint URL (Optional)');
  await endpoint.fill('https://unrelated.example.invalid');
  await first.getByRole('button', { name: 'Remove saved API key' }).click();
  await expect(frame.getByText('Disconnected openai.')).toBeVisible();
  expect(removed).toEqual({ clear_api_key: true });
  await expect(endpoint).toHaveValue('https://unrelated.example.invalid');
  await expect(first.getByRole('button', { name: 'Remove saved API key' })).toHaveCount(0);
});

for (const route of ['models', 'ai-models', 'ai-models-settings']) for (const width of [390, 565, 1440]) {
  test(`model Library retries an add and assigns models on ${route} at ${width}px`, async ({ page }, info) => {
    const catalogEntry = {
      id: 'mlx:audit/local', label: 'Audit local model', provider: 'local_mlx', runtime: 'mlx',
      size_gb: 2, min_ram_gb: 8, tags: ['audit'], description: 'Synthetic local model.',
    };
    const cloudId = 'audit/custom-cloud';
    const pulls: unknown[] = [];
    const catalogue = { models: [] as object[], on_device: { catalog: [catalogEntry], mlx_available: true } };
    await page.route('**/v1/models', route => route.fulfill({ json: catalogue }));
    await page.route('**/v1/models/providers', route => route.fulfill({ json: { providers: [] } }));
    await page.route('**/v1/models/pull', route => {
      const body = route.request().postDataJSON();
      pulls.push(body);
      if (pulls.length === 1) return route.fulfill({ status: 400, json: { error: 'Synthetic model unavailable.' } });
      const isCloud = body.model === cloudId;
      catalogue.models.push(isCloud ? { id: cloudId, provider: 'openrouter', is_cloud: true } : catalogEntry);
      return route.fulfill({ json: { action: isCloud ? 'registered_cloud_model' : 'downloaded' } });
    });
    const routing: unknown[] = [];
    await page.route('**/v1/routing', route => {
      if (route.request().method() !== 'PUT') return route.continue();
      const patch = route.request().postDataJSON();
      routing.push(patch);
      return route.fulfill({ json: { routing: patch } });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await frame.getByRole('tab', { name: 'Library' }).click();
    const panel = frame.getByRole('tabpanel', { name: 'Library' });
    const model = panel.locator('.jg-mh-store-card').filter({ hasText: catalogEntry.label });
    const get = model.getByRole('button', { name: 'Get Audit local model', exact: true });
    await get.click();
    await expect(frame.getByText('Synthetic model unavailable.')).toBeVisible();
    await expect(get).toBeEnabled();
    await get.click();
    await expect(model.getByText('Ready', { exact: true })).toBeVisible();
    await model.getByRole('button', { name: 'Use Everyday' }).click();
    await expect(frame.getByText(/Smart Auto will use/)).toBeVisible();
    await model.getByRole('button', { name: 'Set Main' }).click();
    await expect(frame.getByText(/as your Main Model/)).toBeVisible();
    expect(routing).toEqual([
      { jev_local_model: catalogEntry.id, routing_mode: 'jev' }, { primary: catalogEntry.id },
    ]);

    await panel.getByRole('button', { name: '+ Custom ID' }).click();
    const framePath = await panel.evaluate(() => location.pathname + location.search);
    const report = [{ route, frame: framePath, state: 'form: Custom model ID', controls: await inventoryControls(panel) }];
    const add = panel.getByRole('button', { name: 'Add', exact: true });
    await expect(add).toBeDisabled();
    const runtime = panel.getByLabel('Custom model runtime');
    for (const option of await runtime.locator('option').evaluateAll(nodes => nodes.map(node => (node as HTMLOptionElement).value))) {
      await selectAuditedOption(runtime, option);
    }
    await runtime.selectOption('openrouter');
    const identifier = panel.getByPlaceholder('e.g. anthropic/claude-sonnet-4');
    await identifier.fill(`  ${cloudId}  `);
    await add.click();
    await expect(frame.getByText(`Added ${cloudId} to your models.`)).toBeVisible();
    await expect(identifier).toHaveValue('');
    expect(pulls).toEqual([
      { model: catalogEntry.id, provider: catalogEntry.provider, label: catalogEntry.label },
      { model: catalogEntry.id, provider: catalogEntry.provider, label: catalogEntry.label },
      { model: cloudId, provider: 'openrouter' },
    ]);
    await panel.getByRole('button', { name: 'Close Custom' }).click();
    await expect(identifier).toHaveCount(0);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
