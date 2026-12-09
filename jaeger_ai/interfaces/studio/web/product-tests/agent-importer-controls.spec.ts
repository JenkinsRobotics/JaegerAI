import { expect, inventoryControls, openSettings, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Agent importer rescans and targets each fixture source on ${route} at ${width}px`, async ({ page }, info) => {
    const fixtures = [
      { source: 'fixture-first', name: 'Fixture Agent', path: '/fixture/one', skill_count: 1 },
      { source: 'fixture-second', name: 'Fixture Agent Two', path: '/fixture/two', skill_count: 2 },
    ];
    let scan: 'offline' | 'empty' | 'found' = 'offline';
    let reply: 'rejected' | 'wrong-source' | 'applied-preview' | 'missing-report' | 'confirmed' = 'rejected';
    let releaseImport!: () => void;
    const heldImport = new Promise<void>(resolve => { releaseImport = resolve; });
    let holdImport = false;
    const writes: object[] = [];
    await page.route(url => url.pathname.endsWith('/v1/skills/importers'), request =>
      scan === 'offline' ? request.abort('connectionrefused')
        : request.fulfill({ json: { ok: true, sources: scan === 'found' ? fixtures : [] } }),
    );
    await page.route(url => url.pathname.endsWith('/v1/skills/import'), async request => {
      const body = request.request().postDataJSON();
      writes.push(body);
      const state = reply;
      if (holdImport && !body.dry_run) await heldImport;
      if (state === 'rejected') return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture preview unavailable.' } });
      if (state === 'missing-report') return request.fulfill({ json: { ok: true } });
      return request.fulfill({ json: {
        ok: true, found: true, dry_run: body.dry_run,
        imported_count: body.dry_run && state !== 'applied-preview' ? 0 : 1,
        blocked_count: 0, items: [],
        source: state === 'wrong-source' ? fixtures[1].source : body.source,
      } });
    });
    const panel = await openSettings(page, route, width, 'Import from Agents');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const rescan = panel.getByRole('button', { name: 'Rescan', exact: true });
    await expect(panel.getByText('Agent setup scan unavailable')).toBeVisible();
    await expect(panel.getByText('No external agent installations detected.')).toHaveCount(0);
    await capture('Importer scan unavailable');
    scan = 'empty';
    await rescan.click();
    await expect(panel.getByText('No external agent installations detected.')).toBeVisible();
    await capture('Importer scan found no agents');
    scan = 'found';
    await rescan.click();
    await expect(panel.getByText('Fixture Agent Two', { exact: true })).toBeVisible();
    await expect(panel.getByText('/fixture/two · 2 skill(s)', { exact: true })).toBeVisible();
    await capture('Importer discovered tools');
    const preview = panel.getByRole('button', { name: `Preview (Dry-Run) for ${fixtures[0].name}`, exact: true });
    const apply = panel.getByRole('button', { name: `Import from ${fixtures[0].name}`, exact: true });
    const result = panel.locator('pre');
    await preview.click();
    await expect(panel.getByRole('status')).toHaveText('Fixture preview unavailable.');
    for (const state of ['wrong-source', 'applied-preview'] as const) {
      reply = state;
      await preview.click();
      await expect(panel.getByRole('status')).toHaveText('Gateway did not confirm a preview for this source.', { timeout: 2500 });
      await expect(result).toHaveCount(0);
    }
    reply = 'missing-report';
    await apply.click();
    await expect(panel.getByRole('status')).toHaveText('Gateway did not confirm this import. Check the destination before retrying.');
    await expect(result).toHaveCount(0);
    reply = 'confirmed';
    holdImport = true;
    try {
      await apply.click();
      await expect.poll(() => writes.length).toBe(5);
      await expect(rescan).toBeDisabled();
      await expect(preview).toBeDisabled();
      await expect(panel.getByRole('button', { name: 'Import from Fixture Agent Two', exact: true })).toBeDisabled();
    } finally {
      releaseImport();
    }
    await expect(result).toContainText('"imported_count": 1');
    for (const entry of fixtures) {
      await panel.getByRole('button', { name: `Preview (Dry-Run) for ${entry.name}`, exact: true }).click();
      await expect(result).toContainText('"dry_run": true');
      await expect(result).toContainText('"imported_count": 0');
      await expect(result).toContainText(entry.source);
      await panel.getByRole('button', { name: `Import from ${entry.name}`, exact: true }).click();
      await expect(result).toContainText('"dry_run": false');
      await expect(result).toContainText('"imported_count": 1');
      await expect(result).toContainText(entry.source);
    }
    expect(writes).toEqual([
      ...[true, true, true, false, false].map(dry_run => ({ source: fixtures[0].source, dry_run })),
      ...fixtures.flatMap(entry => [true, false].map(dry_run => ({ source: entry.source, dry_run }))),
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
