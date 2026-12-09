import type { Page } from '@playwright/test';
import type { Document } from '../src/robot/pages/character/character';
import { expect, selectAuditedOption, test } from './audit-fixture';

const descriptions = ['fixture-persona', 'fixture-second'];
const looks = ['flat_2d', 'rig_3d', 'broken_2d'];
function fixtureDocument(avatar = descriptions[0]): Document {
  return {
    schema: 'fixture', avatar, name: avatar === descriptions[0] ? 'Fixture Persona' : 'Fixture Second',
    description: 'Synthetic character pack', version: '1.0', default_profile: 'original', default_representation: 'flat_2d',
    profiles: {
      original: { character: { name: 'Fixture Original', description: 'Synthetic original profile', identity: { role: 'Fixture role', voice_id: 'fixture_voice' },
        prompt: {}, lore: { goals: ['Fixture goal'] }, traits: { expression: { warmth: 0.5 } } } },
      second: { character: { name: 'Fixture Alternate', identity: { role: 'Alternate fixture role' } } },
    },
    representations: Object.fromEntries(looks.map(key => [key, { format: 'fixture', root: key, presentation: {} }])),
    sources: { fixture: 'Synthetic fixture' },
  };
}

async function characterFixture(page: Page, width: number, holdFirstSave?: Promise<void>) {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  const documents = new Map(descriptions.map(pack => [pack, { document: fixtureDocument(pack), revision: 'rev-1', chat_supported: true }]));
  const writes: { document: Document; revision: string }[] = [];
  const activations: unknown[] = [];
  const closed: string[] = [];
  let failNextSave = false;
  await page.route(url => url.pathname === '/packs', route => route.fulfill({ json: [...documents].map(([pack, { document }]) => ({
    pack, name: document.name, description: document.description, version: document.version, card: false, author: 'Fixture', license: 'Fixture license',
  })) }));
  await page.route(url => url.pathname === '/looks', route => route.fulfill({ json: descriptions.flatMap(pack => looks.map(key => ({
    pack, key, name: key, format: key, adapter: 'fixture', body: key !== 'broken_2d', playable: key !== 'broken_2d', reason: 'Fixture look unavailable',
  }))) }));
  await page.route(url => url.pathname === '/settings', route => route.fulfill({ json: { settings: { player: {} } } }));
  await page.route('**/packs/*/document', async route => {
    const pack = new URL(route.request().url()).pathname.split('/')[2];
    const saved = documents.get(pack)!;
    if (route.request().method() === 'GET') return route.fulfill({ json: saved });
    const write = route.request().postDataJSON();
    writes.push(write);
    if (writes.length === 1) await holdFirstSave;
    if (failNextSave) {
      failNextSave = false;
      return route.fulfill({ status: 503, json: { error: 'Fixture save unavailable' } });
    }
    if (write.revision !== saved.revision) return route.fulfill({ status: 409, json: { error: 'Fixture pack changed' } });
    const next = { document: write.document, revision: `rev-${writes.length + 1}`, chat_supported: true };
    documents.set(pack, next);
    await route.fulfill({ json: next });
  });
  await page.route('**/packs/*/check', route => {
    const body = route.request().postDataJSON();
    return body.document.profiles.invalid
      ? route.fulfill({ status: 400, json: { error: 'Fixture refused this profile' } })
      : route.fulfill({ json: { ...body, chat_supported: true } });
  });
  await page.route('**/packs/*/activate', route => {
    const body = route.request().postDataJSON();
    activations.push(body);
    return route.fulfill({ json: { ok: true, profile: body.profile } });
  });
  await page.route('**/players', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [] });
    return route.fulfill({ json: { id: 'fixture-character-player', ...route.request().postDataJSON(),
      viewer: '/fixture-character-preview', status: 'Fixture ready', offers: { emotions: [], reactions: [], actions: [] } } });
  });
  await page.route('**/fixture-character-preview', route => route.fulfill({ body: '<p>Fixture character preview</p>', contentType: 'text/html' }));
  await page.route('**/players/*/close', route => {
    closed.push(new URL(route.request().url()).pathname.split('/')[2]);
    return route.fulfill({ json: { ok: true } });
  });
  await page.route('**/packs/*/files', route => route.fulfill({ json: [{ path: 'docs/profile.txt', kind: 'text', bytes: 9 }] }));
  await page.route('**/packs/*/file?*', route => route.fulfill({ body: 'Synthetic character asset', contentType: 'text/plain' }));

  await page.goto('/#character');
  const pageBody = page.locator('.character-workspace');
  await expect(pageBody.getByRole('heading', { name: 'Fixture Persona', exact: true })).toBeVisible();
  const replaceSavedRole = (role: string) => {
    const current = structuredClone(documents.get(descriptions[0])!);
    current.document.profiles.original.character.identity = { role };
    current.revision = 'rev-from-another-window';
    documents.set(descriptions[0], current);
  };
  return { pageBody, writes, activations, closed, replaceSavedRole, rejectSave: () => { failNextSave = true; } };
}

for (const width of [390, 565, 1440]) {
  test(`Character fields, profiles, traits and appearance controls work at ${width}px`, async ({ page }) => {
    const { pageBody: body, writes, activations, closed, rejectSave } = await characterFixture(page, width);
    const tab = (name: string) => body.getByRole('tab', { name, exact: true });
    const save = body.getByRole('button', { name: 'Save changes' });
    const button = (name: string) => body.getByRole('button', { name, exact: true });
    const field = (name: string) => body.getByRole('textbox', { name, exact: true });
    await expect(save).toBeDisabled();
    await expect(tab('Overview')).toHaveAttribute('tabindex', '0');
    await tab('Overview').press('ArrowRight');
    await expect(tab('Character')).toBeFocused({ timeout: 1500 });
    await expect(body.getByRole('tabpanel', { name: 'Character' })).toBeVisible();
    await selectAuditedOption(body.getByRole('combobox', { name: 'Character profile' }), 'second');
    await expect(field('Role')).toHaveValue('Alternate fixture role');
    await selectAuditedOption(body.getByRole('combobox', { name: 'Character profile' }), 'original');
    for (const [name, value] of Object.entries({
      'Character name': 'Fixture Revised', Description: 'Fixture description', Role: 'Fixture editor',
      'Voice tone': 'Quiet fixture', 'Preferred voice ID': 'fixture_voice_2',
      'Soul · core narrative': 'Fixture narrative', Backstory: 'Fixture backstory', 'Custom instructions': 'Fixture instructions',
      'Speech patterns · one per line': 'Line one\nLine two', 'Goals · one per line': 'First fixture goal\nSecond fixture goal',
    })) await field(name).fill(value);

    await tab('Character').press('ArrowRight');
    await expect(tab('Traits')).toBeFocused();
    const warmth = body.getByRole('slider', { name: /^Warmth/ });
    await warmth.press('End');
    await expect(warmth).toHaveValue('1');
    for (const group of ['expression', 'hexaco', 'special', 'domains']) {
      await selectAuditedOption(body.getByRole('combobox', { name: 'Trait group' }), group);
      if (group === 'expression') await expect(button('Add group')).toBeDisabled();
      else await button('Add group').click();
    }
    await expect(body.getByRole('slider', { name: /^Openness/ })).toHaveValue('0.5');
    await tab('Traits').press('End');
    await expect(tab('Pack settings')).toBeFocused();
    await field('Pack name').fill('Fixture Renamed');
    await field('Version').fill('2.0');
    await field('Pack description').fill('Revised pack description');
    await field('New profile ID').fill('Bad ID');
    await button('Add character profile').click();
    await expect(body.getByRole('status').filter({ hasText: 'unique lowercase profile ID' })).toBeVisible();
    await field('New profile ID').fill('backup');
    await button('Add character profile').click();
    await selectAuditedOption(body.getByLabel('Default character profile'), 'backup');
    await selectAuditedOption(body.getByLabel('Default appearance'), 'rig_3d');
    const profiles = body.locator('details').filter({ has: page.getByText('Character profiles · advanced', { exact: true }) });
    await profiles.locator('summary').press('Enter');
    const profilesInput = profiles.getByRole('textbox', { name: 'Profiles JSON' });
    const originalProfiles = await profilesInput.inputValue();
    await profilesInput.fill('[]');
    await profiles.getByRole('button', { name: 'Apply to draft' }).click();
    await expect(profiles.getByRole('status')).toContainText('Use a JSON object');
    await profilesInput.fill(JSON.stringify({ ...JSON.parse(originalProfiles), invalid: { character: {} } }));
    await profiles.getByRole('button', { name: 'Apply to draft' }).click();
    await expect(profiles.getByRole('status')).toContainText('Fixture refused this profile');
    await profilesInput.fill(originalProfiles);
    await profiles.getByRole('button', { name: 'Apply to draft' }).click();
    await expect(profiles.getByRole('status')).toContainText('Applied to draft');
    const appearances = body.locator('details').filter({ has: page.getByText('Appearance parameters · advanced', { exact: true }) });
    await appearances.locator('summary').press('Enter');
    await appearances.getByRole('button', { name: 'Apply to draft' }).click();
    await expect(appearances.getByRole('status')).toContainText('Applied to draft');
    await body.getByText('Source provenance', { exact: true }).click();
    await expect(body.getByText(/Synthetic fixture/)).toBeVisible();

    rejectSave();
    await save.click();
    await expect(body.getByRole('alert')).toHaveText('Fixture save unavailable');
    await expect(field('Pack name')).toHaveValue('Fixture Renamed');
    await save.click();
    await expect(body.getByRole('status').filter({ hasText: 'Character saved.' })).toBeVisible();
    expect(writes.at(-1)?.document).toMatchObject({
      name: 'Fixture Renamed', version: '2.0', default_profile: 'backup', default_representation: 'rig_3d',
      profiles: { original: { character: { identity: { role: 'Fixture editor' },
        lore: { goals: ['First fixture goal', 'Second fixture goal'] }, traits: { expression: { warmth: 1 } } } } },
    });

    await tab('Looks & controls').click();
    const look = body.getByRole('combobox', { name: 'Appearance' });
    const panel = body.getByRole('tabpanel', { name: 'Looks & controls' });
    await selectAuditedOption(look, 'broken_2d');
    await expect(panel.getByRole('button', { name: 'Preview & interact' })).toBeDisabled();
    await expect(panel.getByRole('button', { name: 'Activate avatar' })).toBeDisabled();
    await selectAuditedOption(look, 'rig_3d');
    await button('Preview & interact').click();
    await expect(body.locator('iframe[title="Character preview"]')).toBeVisible();
    await button('Close preview').click();
    await expect.poll(() => closed).toEqual(['fixture-character-player']);
    await panel.getByRole('button', { name: 'Activate avatar' }).click();
    await expect(panel.getByRole('button', { name: 'Reload active avatar' })).toBeVisible();
    await button('Make default').click();
    await expect(button('★ Startup default')).toBeVisible();
    expect(activations).toEqual([
      { look: 'rig_3d', profile: 'original', revision: 'rev-3' },
      { look: 'rig_3d', profile: 'original', revision: 'rev-3', make_default: true },
    ]);
    await tab('Assets').click();
    await button('profile.txt').click();
    await expect(body.getByText('Synthetic character asset')).toBeVisible();

    const packs = body.getByRole('combobox', { name: 'Choose character' });
    await selectAuditedOption(packs, 'fixture-second');
    await expect(body.getByRole('heading', { name: 'Fixture Second', exact: true })).toBeVisible();
    await selectAuditedOption(packs, 'fixture-persona');
    await expect(body.getByRole('heading', { name: 'Fixture Renamed', exact: true })).toBeVisible();
  });
}

test('Character save preserves newer edits and uses the returned revision on the next save', async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const { pageBody: body, writes } = await characterFixture(page, 565, held);
  await body.getByRole('tab', { name: 'Character', exact: true }).click();
  const role = body.getByRole('textbox', { name: 'Role', exact: true });
  const save = body.getByRole('button', { name: 'Save changes' });
  try {
    await role.fill('First submitted edit');
    await save.click();
    await expect.poll(() => writes.length).toBe(1);
    await role.fill('Newer unsaved edit');
  } finally {
    release();
  }
  await expect(body.getByRole('status').filter({ hasText: 'Character saved.' })).toBeVisible();
  await expect(role).toHaveValue('Newer unsaved edit');
  await expect(save).toBeEnabled();
  await save.click();
  await expect.poll(() => writes.length).toBe(2);
  expect(writes.map(write => write.revision)).toEqual(['rev-1', 'rev-2']);
  expect(writes[1].document.profiles.original.character.identity?.role).toBe('Newer unsaved edit');
  await expect(save).toBeDisabled();
});

test('Character restores a draft after reload and asks before discarding a revision conflict', async ({ page }) => {
  const { pageBody: body, replaceSavedRole } = await characterFixture(page, 565);
  const character = body.getByRole('tab', { name: 'Character', exact: true });
  const role = body.getByRole('textbox', { name: 'Role', exact: true });
  const reload = body.getByRole('button', { name: 'Reload', exact: true });
  const save = body.getByRole('button', { name: 'Save changes' });
  await character.click();
  await role.fill('My local draft');
  replaceSavedRole('Role saved in a second window');
  page.once('dialog', dialog => dialog.accept());
  await page.reload();
  await expect(body.getByRole('status').filter({ hasText: 'Restored your unsaved character edits' })).toBeVisible();
  await character.click();
  await expect(role).toHaveValue('My local draft');
  await save.click();
  await expect(body.getByRole('alert')).toHaveText('Fixture pack changed');
  await expect(role).toHaveValue('My local draft');
  page.once('dialog', dialog => dialog.dismiss());
  await reload.click();
  await expect(role).toHaveValue('My local draft');
  page.once('dialog', dialog => dialog.accept());
  await reload.click();
  await expect(role).toHaveValue('Role saved in a second window');
  await expect(save).toBeDisabled();
});
