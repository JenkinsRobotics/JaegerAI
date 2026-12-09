import { expect, nativeFeature, selectAuditedOption, test } from './audit-fixture';

const setup = () => localStorage.setItem('jaeger.onboarding.dismissed', '1');

for (const width of [390, 565, 1440]) {
  test(`Gateway Tools opens every registered schema and applies filters at ${width}px`, async ({ page }, info) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(setup);
    const received = page.waitForResponse(response => /\/v1\/tools$/.test(response.url()) && response.request().method() === 'GET');
    await page.goto('/#ai-tools');
    const response = await received;
    expect(response.ok()).toBe(true);
    const { tools } = await response.json() as { tools: { name: string; read_only: boolean; schema: unknown }[] };
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const registry = frame.getByRole('region', { name: /^Registered tools/ });
    const access = frame.getByRole('combobox', { name: 'Access', exact: true });
    const search = frame.getByRole('searchbox', { name: 'Search tools and commands' });
    const rows = registry.locator('.jg-tools-list details');
    expect(tools.length).toBeGreaterThan(0);
    for (const value of ['read', 'actions', 'all']) {
      const expected = tools.filter(tool => value === 'all' || (value === 'read') === tool.read_only).length;
      await selectAuditedOption(access, value);
      await expect(rows).toHaveCount(expected);
    }
    await search.fill('no fixture registry match');
    await expect(registry.getByText('No tools match the current filters.')).toBeVisible();
    await expect(frame.getByText('No slash commands match the search.')).toBeVisible();
    await search.clear();
    await expect(rows).toHaveCount(tools.length);

    const schemaByName = new Map(tools.map(tool => [tool.name, tool.schema]));
    const results = [];
    try {
      for (const row of await rows.all()) {
        const summary = row.locator('summary');
        const name = (await summary.locator('code').textContent())!;
        const result = { name, width, opened: false, schemaMatches: false, closed: false };
        results.push(result);
        await summary.press('Enter');
        const schema = row.locator('pre');
        await expect(schema).toBeVisible();
        result.opened = true;
        expect(JSON.parse((await schema.textContent())!)).toEqual(schemaByName.get(name));
        result.schemaMatches = true;
        await summary.press('Space');
        await expect(schema).toBeHidden();
        result.closed = true;
      }
    } finally {
      await info.attach('gateway-tool-schema-results', { body: JSON.stringify(results), contentType: 'application/json' });
    }
  });
}

for (const width of [390, 565, 1440]) test(`Gateway source editor preserves edits on conflict and saves a fixture scaffold at ${width}px`, async ({ page }) => {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(setup);
  const directory = 'packages/jaeger-tools/src/jaeger_tools/custom';
  const originalPath = `${directory}/original_fixture.py`;
  const newPath = `${directory}/audit_scaffold.py`;
  const stored = new Map([[originalPath, { source: '# Original fixture\n', revision: 'original-1' }]]);
  const writes: { path: string; source: string; revision: string | null }[] = [];
  await page.route('**/v1/tools/catalog', route => route.fulfill({ json: {
    slash_commands: [{ name: '/audit', description: 'Synthetic audit command', surface: 'fixture' }],
    sources: [...stored.keys()].map(path => ({ path, label: path.split('/').at(-1) })),
  } }));
  await page.route('**/v1/tools/source*', route => {
    if (route.request().method() === 'GET') {
      const path = new URL(route.request().url()).searchParams.get('path')!;
      return route.fulfill({ json: { path, ...stored.get(path) } });
    }
    const write = route.request().postDataJSON();
    writes.push(write);
    if (write.source === 'def broken(') return route.fulfill({ status: 400, json: { error: 'Fixture syntax error.' } });
    if ((stored.get(write.path)?.revision ?? null) !== write.revision) {
      return route.fulfill({ status: 409, json: { error: 'Fixture source changed on disk.' } });
    }
    const current = { source: write.source, revision: `saved-${writes.length}` };
    stored.set(write.path, current);
    return route.fulfill({ json: { path: write.path, ...current } });
  });

  await page.goto('/#ai-tools');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const editor = frame.getByRole('region', { name: 'Tool source editor', exact: true });
  await frame.getByRole('link', { name: 'Open source editor' }).click();
  await expect(editor.getByRole('heading', { name: 'Tool source editor' })).toBeInViewport();
  const source = editor.getByRole('combobox', { name: 'Source file' });
  const create = editor.getByRole('button', { name: 'New tool module' });
  await selectAuditedOption(source, originalPath);
  const original = editor.getByRole('textbox', { name: originalPath, exact: true });
  await expect(original).toHaveValue('# Original fixture\n');
  const save = editor.getByRole('button', { name: 'Save to repository' });
  await expect(save).toBeDisabled();
  await original.fill('# Unsaved fixture\n');
  await expect(source).toBeDisabled();
  await expect(create).toBeDisabled();
  stored.set(originalPath, { source: '# Concurrent fixture\n', revision: 'original-2' });
  await save.click();
  await expect(editor.getByRole('alert')).toContainText('Fixture source changed on disk.');
  await expect(original).toHaveValue('# Unsaved fixture\n');
  await editor.getByRole('button', { name: 'Discard changes' }).click();
  await editor.getByRole('button', { name: 'Reload source' }).click();
  await expect(original).toHaveValue('# Concurrent fixture\n');

  await create.click();
  await expect(create).toHaveAttribute('aria-expanded', 'true');
  const name = editor.getByRole('textbox', { name: 'Module name' });
  const scaffold = editor.getByRole('button', { name: 'Create scaffold' });
  await name.fill('invalid-name');
  await scaffold.click();
  await expect(original).toHaveValue('# Concurrent fixture\n');
  await name.fill('audit_scaffold');
  await scaffold.click();
  await expect(create).toHaveAttribute('aria-expanded', 'false');
  const newFile = editor.getByRole('textbox', { name: newPath, exact: true });
  await expect(newFile).toHaveValue(/Implement the audit_scaffold tool/);
  await newFile.fill('def broken(');
  await save.click();
  await expect(editor.getByRole('alert')).toContainText('Fixture syntax error.');
  await expect(newFile).toHaveValue('def broken(');
  await editor.getByRole('button', { name: 'Discard changes' }).click();
  await save.click();
  await expect(editor.getByRole('status')).toContainText('Python syntax check passed.');
  await expect(source).toHaveValue(newPath);
  expect(writes.map(({ path, revision }) => ({ path, revision }))).toEqual([
    { path: originalPath, revision: 'original-1' }, { path: newPath, revision: null }, { path: newPath, revision: null },
  ]);
});
