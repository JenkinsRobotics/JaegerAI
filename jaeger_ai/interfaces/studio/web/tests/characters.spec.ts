import { test, expect } from '@playwright/test';
import { cpSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
const headers = { 'X-Jaeger-Request': '1' };
let library: string;
let original: Record<string, unknown>;

test.beforeEach(async ({ request }) => {
  original = (await (await request.get('/api/settings')).json()).avatar;
  library = mkdtempSync(join(tmpdir(), 'jaeger-character-ui-'));
  cpSync(resolve('../jaeger_agent/ui/avatars/jaeger'), join(library, 'jaeger'), { recursive: true });
  const setup = await request.post('/api/avatar/settings', { headers, data: { ...original, library_dir: library, pack: 'jaeger', representation: 'mascot_2d', enabled: false } });
  expect(setup.ok()).toBe(true);
  const loaded = await (await request.get('/packs/jaeger/document')).json();
  loaded.document.default_profile = 'custom';
  loaded.document.profiles = { custom: { character: { name: 'Jaeger', identity: { role: 'A character under review', voice_id: 'af_heart', voice_tone: 'Calm' }, prompt: { soul: 'Original narrative' }, traits: { expression: { warmth: .55 } }, lore: { ideals: ['Be helpful'] } } } };
  expect((await request.post('/packs/jaeger/document', { headers, data: loaded })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  await request.post('/api/avatar/settings', { headers, data: original });
  rmSync(library, { recursive: true, force: true });
});

async function openCharacter(page: import('@playwright/test').Page) {
  await page.goto('/#avatars');
  await page.locator('.pack-card-open').click();
  await expect(page).toHaveURL(/#character$/);
  await expect(page.getByRole('combobox', { name: 'Choose character' })).toHaveValue('jaeger');
  await expect(page.getByRole('tab', { name: 'Character', exact: true })).toBeVisible();
}

test('character, traits, defaults and assets edit and persist through the real pack service', async ({ page, request }) => {
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  await openCharacter(page);
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await expect(page.getByLabel('Role', { exact: true })).toHaveValue('A character under review');
  await page.getByLabel('Soul · core narrative').fill('Updated narrative');
  await expect(page.getByRole('button', { name: 'Activate avatar', exact: true })).toBeDisabled();
  await page.getByRole('tab', { name: 'Traits', exact: true }).click();
  await page.getByRole('slider', { name: 'Warmth' }).focus();
  await page.keyboard.press('Home'); await page.keyboard.press('ArrowRight');
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  await expect(page.getByText(/Character saved\./)).toBeVisible();
  let saved = await (await request.get('/packs/jaeger/document')).json();
  expect(saved.document.profiles.custom.character.prompt.soul).toBe('Updated narrative');
  expect(saved.document.profiles.custom.character.traits.expression.warmth).toBe(.01);
  await page.getByRole('tab', { name: 'Pack settings', exact: true }).click();
  await page.getByRole('combobox', { name: 'Default appearance', exact: true }).selectOption('mascot_led');
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Save changes', exact: true })).toBeDisabled();
  await page.reload();
  await expect(page).toHaveURL(/#character$/);
  await expect(page.getByText('mascot_led', { exact: true })).toBeVisible();
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await expect(page.getByLabel('Soul · core narrative')).toHaveValue('Updated narrative');
  await page.getByRole('tab', { name: 'Assets', exact: true }).click();
  await page.getByRole('button', { name: 'avatar.yaml', exact: true }).click();
  await expect(page.locator('.demo-preview pre')).toContainText('Updated narrative');
  expect(errors).toEqual([]);
});

test('activation, interactive preview and narrow layout work without another agent', async ({ page, request }) => {
  test.setTimeout(90000);
  await openCharacter(page);
  await page.getByRole('button', { name: 'Activate avatar', exact: true }).click();
  await expect(page.getByText(/is active for this session/)).toBeVisible();
  const selected = (await (await request.get('/api/settings')).json()).avatar;
  expect(selected.enabled).toBe(true);
  expect(selected.apply_persona).toBe(true);
  expect(selected.profile).toBe('custom');
  await page.getByRole('tab', { name: 'Looks & controls' }).click();
  await page.getByRole('combobox', { name: 'Appearance', exact: true }).selectOption('mascot_led');
  await page.getByRole('tabpanel').getByRole('button', { name: 'Activate avatar', exact: true }).click();
  await expect(page.getByText(/jaeger\/mascot_led is active/)).toBeVisible();
  await page.getByRole('button', { name: 'Preview & interact' }).click();
  await expect(page.locator('iframe[title="Character preview"]')).toBeVisible();
  await page.getByRole('button', { name: 'joy', exact: true }).click();
  await page.getByRole('button', { name: 'Close preview' }).click();
  await expect.poll(async () => (await (await request.get('/players')).json()).length).toBe(0);
  await page.getByRole('tab', { name: 'Traits', exact: true }).click();
  await page.setViewportSize({ width: 700, height: 900 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: '/tmp/jaeger-character-narrow.png' });
  expect((await (await request.get('/api/state')).json()).status).not.toBe('working');
});

test('stale saves and invalid advanced settings stay visible without discarding edits', async ({ page, request }) => {
  await openCharacter(page);
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await page.getByLabel('Role', { exact: true }).fill('Unsaved local role');
  const newer = await (await request.get('/packs/jaeger/document')).json();
  newer.document.name = 'New external name';
  await request.post('/packs/jaeger/document', { headers, data: newer });
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('changed since');
  await expect(page.getByLabel('Role', { exact: true })).toHaveValue('Unsaved local role');
  page.once('dialog', d => d.accept());
  await page.getByRole('button', { name: 'Reload', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'New external name' })).toBeVisible();
  await page.getByRole('tab', { name: 'Pack settings', exact: true }).click();
  await page.getByText('Character profiles · advanced', { exact: true }).click();
  await page.getByLabel('Profiles JSON').fill('{"bad":{"character":{"permissions":{"shell":true}}}}');
  await page.locator('details').filter({ has: page.getByLabel('Profiles JSON') }).getByRole('button', { name: 'Apply to draft' }).click();
  await expect(page.getByRole('status').filter({ hasText: /default_profile|runtime state/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save changes', exact: true })).toBeDisabled();
});


test('new profiles and unsaved character edits survive section navigation', async ({ page }) => {
  await openCharacter(page);
  await page.getByRole('tab', { name: 'Pack settings', exact: true }).click();
  await page.getByLabel('New profile ID').fill('alternate');
  await page.getByRole('button', { name: 'Add character profile', exact: true }).click();
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await page.getByRole('combobox', { name: 'Character profile', exact: true }).selectOption('alternate');
  await page.getByLabel('Role', { exact: true }).fill('A new character draft');
  await page.getByRole('button', { name: 'Chat section', exact: true }).click();
  await page.getByRole('button', { name: 'Avatar section', exact: true }).click();
  await page.getByRole('button', { name: 'Character', exact: true }).click();
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await page.getByRole('combobox', { name: 'Character profile', exact: true }).selectOption('alternate');
  await expect(page.getByLabel('Role', { exact: true })).toHaveValue('A new character draft');
  await page.getByRole('tab', { name: 'Traits', exact: true }).click();
  await page.getByRole('button', { name: 'Add group', exact: true }).click();
  await expect(page.getByRole('slider')).toHaveCount(8);
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  await expect(page.getByText(/Character saved\./)).toBeVisible();
  await page.screenshot({ path: '/tmp/jaeger-character-wide.png' });
});


test('portrait cards show authored data, activate and open the standalone Character page', async ({ page, request }) => {
  await page.goto('/#avatars');
  const card = page.getByRole('article', { name: 'Jaeger', exact: true });
  await expect(card).toContainText('A character under review');
  await expect(card.locator('.pack-card-traits')).toContainText('warmth');
  await expect(card.locator('.pack-card-traits')).toContainText('55');
  await card.getByRole('button', { name: 'Activate', exact: true }).click();
  await expect(card.getByRole('button', { name: '✓ Active', exact: true })).toBeDisabled();
  expect((await (await request.get('/api/settings')).json()).avatar.enabled).toBe(true);
  await card.getByRole('button', { name: 'Show details for Jaeger' }).click();
  await expect(page.getByRole('complementary', { name: 'Details' })).toContainText('Jaeger');
  await page.getByRole('button', { name: 'Details', exact: true }).click();
  await page.setViewportSize({ width: 700, height: 900 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: '/tmp/jaeger-cards-narrow.png' });
  await card.getByRole('button', { name: 'Open character', exact: true }).click();
  await expect(page).toHaveURL(/#character$/);
  await expect(page.getByRole('combobox', { name: 'Choose character' })).toHaveValue('jaeger');
  await page.getByRole('button', { name: 'Avatar section', exact: true }).click();
  await page.getByRole('button', { name: 'Avatar library', exact: true }).click();
  await page.getByRole('button', { name: 'View', exact: true }).click();
  await page.getByRole('menuitemradio', { name: /List view/ }).click();
  await expect(page.locator('.pack-list')).toContainText('Jaeger');
  await page.locator('.pack-list').getByRole('button', { name: 'Open', exact: true }).click();
  await expect(page).toHaveURL(/#character$/);
});


test('the Character sidebar and picker retain each character draft independently', async ({ page, request }) => {
  cpSync(join(library, 'jaeger'), join(library, 'companion'), { recursive: true });
  const companion = await (await request.get('/packs/companion/document')).json();
  companion.document.name = 'Companion';
  expect((await request.post('/packs/companion/document', { headers, data: companion })).ok()).toBe(true);
  await page.goto('/#character');
  const picker = page.getByRole('combobox', { name: 'Choose character' });
  await picker.selectOption('jaeger');
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await page.getByLabel('Role', { exact: true }).fill('Draft for Jaeger');
  await picker.selectOption('companion');
  await expect(page.getByRole('heading', { name: 'Companion', exact: true })).toBeVisible();
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await expect(page.getByLabel('Role', { exact: true })).toHaveValue('A character under review');
  await picker.selectOption('jaeger');
  await page.getByRole('tab', { name: 'Character', exact: true }).click();
  await expect(page.getByLabel('Role', { exact: true })).toHaveValue('Draft for Jaeger');
  await page.getByRole('button', { name: 'Avatar library', exact: true }).click();
  await page.getByRole('button', { name: 'Character', exact: true }).click();
  await expect(picker).toHaveValue('jaeger');
});

test('startup defaults include the selected profile and remain separate from temporary activation', async ({page, request}) => {
  const document = await (await request.get('/packs/jaeger/document')).json();
  document.document.profiles.alternate = {character:{name:'Alternate character',identity:{role:'Temporary profile'}}};
  expect((await request.post('/packs/jaeger/document',{headers,data:document})).ok()).toBe(true);
  await openCharacter(page);
  await page.getByRole('button',{name:'Make default',exact:true}).click();
  await expect(page.getByRole('button',{name:'★ Startup default',exact:true})).toBeVisible();
  await page.getByRole('combobox',{name:'Character profile',exact:true}).selectOption('alternate');
  await expect(page.getByRole('button',{name:'Make default',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Activate avatar',exact:true}).click();
  await expect(page.getByRole('button',{name:'Reload active avatar',exact:true})).toBeVisible();
  const settings = await (await request.get('/api/settings')).json();
  expect(settings.avatar.profile).toBe('alternate');
  expect(settings.avatar_default.profile).toBe('custom');
  await expect.poll(async()=>(await(await request.get('/api/state')).json()).robot_name).toBe('Alternate character');
  await page.getByRole('combobox',{name:'Character profile',exact:true}).selectOption('custom');
  await expect(page.getByRole('button',{name:'Activate avatar',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'★ Startup default',exact:true})).toBeVisible();
});
