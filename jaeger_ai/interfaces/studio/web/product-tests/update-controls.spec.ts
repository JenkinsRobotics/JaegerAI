import { expect, inventoryControls, test } from './audit-fixture';

const fixture = {
  version: '1.0.0', installation: 'package', can_install: true, can_restart: true,
  releases: 'https://audit.example.invalid/releases', release_url: 'https://audit.example.invalid/releases/1.1.0',
  latest_release: 'v1.1.0', update_available: true, automatic: true,
  extras: ['voice'], available_extras: ['voice', 'avatar'], extras_source: 'review', migration_available: false,
};

for (const width of [390, 565, 1440]) {
  test(`Updates reviews extras, installs and reports restart status at ${width}px`, async ({ page, context }, info) => {
    const state = { ...fixture, pending_version: '', phase: '', error: '', progress: '' };
    const preferences: unknown[] = [];
    const installs: unknown[] = [];
    let checks = 0;
    let restarts = 0;
    await page.route('**/api/updates', route => route.fulfill({ json: state }));
    await page.route('**/api/updates/preferences', route => {
      const body = route.request().postDataJSON();
      preferences.push(body);
      if (preferences.length === 1) return route.fulfill({ status: 503, json: { error: 'Fixture preference could not be saved.' } });
      state.automatic = body.automatic;
      return route.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/updates/check', route => {
      checks++;
      return route.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/updates/install', route => {
      installs.push(route.request().postDataJSON());
      state.pending_version = state.latest_release;
      state.progress = 'Fixture update prepared.';
      return route.fulfill({ json: { ok: true } });
    });
    await page.route('**/app/restart', route => {
      restarts++;
      state.phase = 'failed';
      state.error = 'Fixture restart did not start.';
      return route.fulfill({ json: { ok: true } });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await context.route(fixture.releases, route => route.fulfill({ contentType: 'text/html', body: '<p>Fixture releases page</p>' }));
    await context.route(fixture.release_url, route => route.fulfill({ contentType: 'text/html', body: '<p>Fixture release notes</p>' }));
    await page.goto('/#updates');
    const automatic = page.getByRole('checkbox', { name: 'Check automatically at startup and daily' });
    const install = page.getByRole('button', { name: 'Install v1.1.0', exact: true });
    await expect(install).toBeDisabled();
    const report = [{ route: 'updates', frame: '/', state: 'Available update and release controls', controls: await inventoryControls(page.locator('.settings-page')) }];
    await automatic.click();
    await expect(page.getByRole('alert').filter({ hasText: 'Fixture preference could not be saved.' })).toBeVisible();
    await expect(automatic).toBeChecked();
    await automatic.click();
    await expect(automatic).not.toBeChecked();
    await page.getByRole('button', { name: 'Check for updates' }).click();
    await expect(install).toBeDisabled();
    const notes = page.getByRole('link', { name: 'v1.1.0', exact: true });
    await expect(notes).toHaveAttribute('href', state.release_url);
    const notesReady = page.waitForEvent('popup');
    await notes.click();
    const notesPopup = await notesReady;
    await expect(notesPopup.getByText('Fixture release notes')).toBeVisible();
    await notesPopup.close();
    const releases = page.getByRole('link', { name: /Releases/ });
    await expect(releases).toHaveAttribute('href', state.releases);
    const popupReady = page.waitForEvent('popup');
    await releases.click();
    const popup = await popupReady;
    await expect(popup.getByText('Fixture releases page')).toBeVisible();
    await popup.close();
    const extras = page.getByText('Installation extras', { exact: true });
    await extras.click();
    await expect(page.getByRole('checkbox', { name: 'voice', exact: true })).toBeHidden();
    await extras.click();
    await expect(page.getByRole('checkbox', { name: 'voice', exact: true })).toBeVisible();
    await page.getByRole('checkbox', { name: 'voice', exact: true }).uncheck();
    await page.getByRole('checkbox', { name: 'avatar', exact: true }).check();
    await page.getByRole('checkbox', { name: 'I reviewed the extras for this installation' }).check();
    await install.click();
    await expect(page.getByRole('status').filter({ hasText: /still running 1\.0\.0/ })).toBeVisible();
    await page.getByRole('button', { name: 'Restart now' }).click();
    await expect(page.getByRole('alert').filter({ hasText: 'Fixture restart did not start.' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Restart now' })).toBeEnabled();
    expect(preferences).toEqual([{ automatic: false }, { automatic: false }]);
    expect(checks).toBe(1);
    expect(installs).toEqual([{ tag: 'v1.1.0', extras: ['avatar'] }]);
    expect(restarts).toBe(1);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('migration reviews a new source with credential copying off by default', async ({ page }) => {
  await page.route('**/api/updates', route => route.fulfill({ json: { ...fixture, migration_available: true } }));
  await page.route('**/api/updates/legacy/preview', route => {
    const { source } = route.request().postDataJSON();
    return route.fulfill({ json: {
      source, fingerprint: `audit:${source}`, name: 'Fixture legacy app', avatar: 'Audit avatar',
      provider: 'fixture', credential_count: 1, connections: [], notes: ['Fixture migration note.'],
      suggested_destination: '/fixture/proposed',
    } });
  });
  let prepared: unknown;
  await page.route('**/api/updates/legacy/prepare', route => {
    prepared = route.request().postDataJSON();
    return route.fulfill({ json: { destination: '/fixture/new', conversations: 2, launch_command: 'fixture launch' } });
  });
  await page.goto('/#updates');
  const migration = page.getByRole('region', { name: 'Upgrade a personal installation' });
  const source = migration.getByLabel('Old installation or instance folder');
  const review = migration.getByRole('button', { name: 'Review migration' });
  const destination = migration.getByLabel('New instance folder');
  const credentialCopy = migration.getByRole('checkbox', { name: 'Copy saved credentials into the new private instance' });
  await expect(review).toBeDisabled();
  await source.fill('/fixture/first');
  await review.click();
  await expect(destination).toHaveValue('/fixture/proposed');
  await expect(credentialCopy).not.toBeChecked();
  await credentialCopy.check();
  await source.fill('/fixture/second');
  await expect(destination).toHaveCount(0);
  await review.click();
  await expect(credentialCopy).not.toBeChecked({ timeout: 2500 });
  await destination.fill('/fixture/new');
  await migration.getByRole('button', { name: 'Create migrated instance' }).click();
  await expect(migration.getByRole('status')).toContainText('with 2 imported conversations.');
  await expect(migration.getByLabel('Launch command (uses port 8796)')).toHaveValue('fixture launch');
  expect(prepared).toEqual({ source: '/fixture/second', fingerprint: 'audit:/fixture/second', destination: '/fixture/new', credentials: false });
});

test('same-version repair requires its own confirmation and keeps the recorded extras', async ({ page }) => {
  await page.route('**/api/updates', route => route.fulfill({ json: {
    ...fixture, version: '1.1.0', update_available: false, extras_source: 'recorded',
  } }));
  let repair: unknown;
  await page.route('**/api/updates/install', route => {
    repair = route.request().postDataJSON();
    return route.fulfill({ status: 409, json: { error: 'Fixture repair is temporarily unavailable.' } });
  });
  await page.goto('/#updates');
  await expect(page.getByRole('status').filter({ hasText: 'Up to date' })).toBeVisible();
  await page.getByText('Installation extras', { exact: true }).click();
  await expect(page.getByRole('checkbox', { name: 'voice', exact: true })).toBeChecked();
  await page.getByText('Installation extras', { exact: true }).click();
  await page.getByText('Repair installation', { exact: true }).click();
  const reinstall = page.getByRole('button', { name: 'Reinstall v1.1.0', exact: true });
  await expect(reinstall).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Reinstall this release' }).check();
  await reinstall.click();
  await expect(page.getByRole('alert').filter({ hasText: 'Fixture repair is temporarily unavailable.' })).toBeVisible();
  expect(repair).toEqual({ tag: 'v1.1.0', extras: ['voice'], reinstall: true });
  await expect(reinstall).toBeEnabled();
});
