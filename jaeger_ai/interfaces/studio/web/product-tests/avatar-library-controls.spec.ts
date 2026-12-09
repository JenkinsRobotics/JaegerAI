import type { Page } from '@playwright/test';
import { expect, test } from './audit-fixture';

const packs = [
  { pack: 'fixture-alpha', name: 'Fixture Alpha', version: '2.3', author: 'Mira', looks: ['flat_2d', 'matrix_led'] },
  { pack: 'fixture-bravo', name: 'Fixture Bravo', version: '1.10', author: 'Ada', looks: ['rig_3d'] },
  { pack: 'fixture-charlie', name: 'Fixture Charlie', version: '10.0', author: 'Ada', looks: ['portrait_2d', 'stage_3d', 'broken_2d'] },
];
const looks = packs.flatMap(pack => pack.looks.map(key => ({
  pack: pack.pack, key, name: key, format: key, adapter: 'fixture-adapter', playable: !key.startsWith('broken'),
  body: !key.startsWith('broken'), reason: key.startsWith('broken') ? 'Fixture body unavailable' : '',
})));

async function setupLibrary(page: Page, width: number, settingsRead?: { pending: Promise<void>; offline?: boolean }, route = 'config-avatars') {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  let selected = 'fixture-bravo/rig_3d';
  let rejected = true;
  const activations: { pack: string; body: unknown }[] = [];
  const previews: unknown[] = [];
  await page.route(url => url.pathname === '/packs', route => route.fulfill({ json: packs.map(pack => ({
    ...pack, card: false, description: 'Synthetic description', license: 'Fixture license', default_representation: pack.looks[0],
  })) }));
  await page.route(url => url.pathname === '/looks', route => route.fulfill({ json: looks }));
  await page.route(url => url.pathname === '/settings', async route => {
    const snapshot = selected;
    await settingsRead?.pending;
    if (settingsRead?.offline) return route.fulfill({ status: 503, json: { error: 'Fixture avatar settings unavailable' } });
    return route.fulfill({ json: { settings: { player: { avatar: snapshot } }, selected_avatar: snapshot } });
  });
  await page.route('**/packs/*/activate', route => {
    const pack = new URL(route.request().url()).pathname.split('/')[2];
    const body = route.request().postDataJSON();
    activations.push({ pack, body });
    if (rejected) {
      rejected = false;
      return route.fulfill({ status: 409, json: { error: 'Fixture cannot activate this look yet' } });
    }
    selected = pack + '/' + body.look;
    return route.fulfill({ json: { ok: true, avatar: selected } });
  });
  await page.route('**/players', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [] });
    const body = route.request().postDataJSON();
    previews.push(body);
    return route.fulfill({ json: { id: 'fixture-player', look: body.look, size: body.size, fps: body.fps, viewer: '/fixture-avatar-preview', status: 'Fixture ready', offers: { emotions: [], reactions: [], actions: [] } } });
  });
  await page.route('**/fixture-avatar-preview', route => route.fulfill({ body: '<p>Fixture avatar preview</p>', contentType: 'text/html' }));
  await page.goto(`/#${route}`);
  return { library: page.locator('.library'), activations, previews };
}

for (const route of ['avatars', 'config-avatars']) for (const width of [390, 565, 1440]) {
  test(`Avatar Packs keyboard menus, filters, details, activation and Play work on ${route} at ${width}px`, async ({ page }) => {
    const { library, activations, previews } = await setupLibrary(page, width, undefined, route);
    const button = (label: string) => library.getByRole('button', { name: label, exact: true });
    const card = (name: string) => library.getByRole('article', { name, exact: true });
    const names = () => library.getByRole('article').evaluateAll(nodes => nodes.map(node => node.getAttribute('aria-label')));
    const details = library.getByRole('complementary', { name: 'Details' });
    await expect(card('Fixture Alpha')).toBeVisible();
    const sort = button('Sort');
    await sort.press('ArrowDown');
    const menu = library.getByRole('menu', { name: 'Sort' });
    const option = (label: string) => menu.getByRole('menuitemradio', { name: label, exact: true });
    await expect(option('Name')).toBeFocused({ timeout: 1500 });
    await option('Name').press('ArrowUp');
    await expect(option('Looks')).toBeFocused();
    await option('Looks').press('ArrowUp');
    await expect(option('Version')).toBeFocused();
    await option('Version').press('Enter');
    await expect(menu).toBeHidden();
    await expect(sort).toBeFocused();
    expect(await names()).toEqual(['Fixture Bravo', 'Fixture Alpha', 'Fixture Charlie']);
    await sort.press('ArrowUp');
    await expect(option('Looks')).toBeFocused();
    await option('Looks').press('Home');
    await expect(option('Name')).toBeFocused();
    await option('Name').press('End');
    await expect(option('Looks')).toBeFocused();
    await option('Looks').press('Escape');
    await expect(sort).toBeFocused();
    await expect(menu).toBeHidden();

    for (const [kind, expected] of [
      ['LED', ['Fixture Alpha']], ['3D', ['Fixture Bravo', 'Fixture Charlie']],
      ['2D', ['Fixture Alpha', 'Fixture Charlie']], ['All', ['Fixture Bravo', 'Fixture Alpha', 'Fixture Charlie']],
    ] as const) {
      await button(kind).click();
      await expect.poll(names).toEqual(expected);
    }
    const search = library.getByRole('searchbox', { name: 'Filter packs' });
    await search.fill('Ada');
    await expect.poll(names).toEqual(['Fixture Bravo', 'Fixture Charlie']);
    await search.fill('missing synthetic pack');
    await expect(library.getByText('No pack matches.')).toBeVisible();
    await search.clear();

    await button('View').click();
    await library.getByRole('menuitemradio', { name: 'List view' }).click();
    const table = library.getByRole('table');
    const version = table.getByRole('columnheader', { name: /Version/ });
    await version.getByRole('button').click();
    await expect(version).toHaveAttribute('aria-sort', 'descending');
    await expect(table.locator('tbody tr').first().getByRole('button', { name: /^Fixture Charlie/ })).toBeVisible();
    const name = table.getByRole('columnheader', { name: /Name/ });
    await name.getByRole('button').click();
    await expect(name).toHaveAttribute('aria-sort', 'ascending');
    const count = table.getByRole('columnheader', { name: /Looks/ });
    await count.getByRole('button').click();
    await expect(count).toHaveAttribute('aria-sort', 'ascending');
    await button('View').click();
    await library.getByRole('menuitemradio', { name: 'Gallery view' }).click();
    await expect(table).toBeHidden();

    const alpha = card('Fixture Alpha');
    const flat = alpha.getByRole('button', { name: '2D · flat 2d' });
    await flat.click();
    await expect(library.getByRole('status')).toHaveText('Fixture cannot activate this look yet');
    await expect(flat).toHaveAttribute('aria-pressed', 'false');
    await flat.click();
    await expect(flat).toHaveAttribute('aria-pressed', 'true');
    await expect(alpha.getByRole('button', { name: /Active/ })).toBeDisabled();
    await alpha.getByRole('button', { name: 'Show details for Fixture Alpha' }).click();
    await expect(details.getByRole('heading', { name: 'Fixture Alpha' })).toBeVisible();
    await button('Details').click();
    await expect(details).toBeHidden();
    await button('Details').click();
    await expect(details.getByText('Fixture license')).toBeVisible();
    const alternate = details.getByRole('listitem').filter({ hasText: 'matrix led' });
    await alternate.getByRole('button', { name: 'Activate' }).click();
    await expect(alternate.getByRole('button', { name: 'Active' })).toBeDisabled();
    await details.getByRole('listitem').filter({ hasText: 'flat 2d' }).getByRole('button', { name: 'Play' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route === 'config-avatars' ? 'config-demo' : 'demo');
    await expect(page.locator('iframe[title="fixture-alpha/flat_2d on the demo stage"]')).toBeVisible();
    expect(previews).toContainEqual({ look: 'fixture-alpha/flat_2d', size: 512, fps: 30 });
    expect(activations).toEqual([
      { pack: 'fixture-alpha', body: { look: 'flat_2d' } },
      { pack: 'fixture-alpha', body: { look: 'flat_2d' } },
      { pack: 'fixture-alpha', body: { look: 'matrix_led' } },
    ]);
    await page.goBack();
    await card('Fixture Charlie').getByRole('button', { name: 'Open character' }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'character');
    await expect(page.getByRole('combobox', { name: 'Choose character' })).toHaveValue('fixture-charlie');
  });
}

test('Avatar Packs stays usable when the avatar settings read is stalled and then fails', async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const { library } = await setupLibrary(page, 565, { pending: held, offline: true });
  const card = library.getByRole('article', { name: 'Fixture Alpha' });
  try {
    await expect(card).toBeVisible({ timeout: 2200 });
    await card.getByRole('button', { name: 'Show details for Fixture Alpha' }).click();
    await expect(library.getByRole('complementary', { name: 'Details' })).toBeVisible();
  } finally {
    release();
  }
  await expect(library.getByRole('status')).toHaveText('Fixture avatar settings unavailable');
  await expect(card).toBeVisible();
});

test('Avatar Packs discards a settings response that predates an activation', async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const reading = page.waitForRequest(request => new URL(request.url()).pathname === '/settings');
  const { library } = await setupLibrary(page, 565, { pending: held });
  await reading;
  const appearance = library.getByRole('article', { name: 'Fixture Alpha' }).getByRole('button', { name: '2D · flat 2d' });
  const oldReply = page.waitForResponse(response => new URL(response.url()).pathname === '/settings');
  try {
    await appearance.click();
    await expect(library.getByRole('status')).toHaveText('Fixture cannot activate this look yet');
    await appearance.click();
    await expect(appearance).toHaveAttribute('aria-pressed', 'true');
  } finally {
    release();
  }
  expect((await (await oldReply).json()).selected_avatar).toBe('fixture-bravo/rig_3d');
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(appearance).toHaveAttribute('aria-pressed', 'true');
  await expect(library.getByRole('status')).toContainText('fixture-alpha/flat_2d is active');
});

for (const width of [390, 565, 1440]) {
  test(`Avatar Packs opens the intended character from list and details at ${width}px`, async ({ page }) => {
    const { library, activations } = await setupLibrary(page, width);
    const alpha = library.getByRole('article', { name: 'Fixture Alpha' });
    const activate = alpha.getByRole('button', { name: 'Activate', exact: true });
    await activate.click();
    await expect(library.getByRole('status')).toHaveText('Fixture cannot activate this look yet');
    await activate.click();
    await expect(alpha.getByRole('button', { name: /Active/ })).toBeDisabled();
    expect(activations).toEqual(Array.from({ length: 2 }, () => ({ pack: 'fixture-alpha', body: { look: 'flat_2d' } })));

    const sort = library.getByRole('button', { name: 'Sort', exact: true });
    await sort.press('Enter');
    const menu = library.getByRole('menu', { name: 'Sort' });
    const selected = menu.getByRole('menuitemradio', { name: 'Name', exact: true });
    await expect(selected).toBeFocused();
    await selected.press('Tab');
    await expect(menu).toBeHidden();
    const view = library.getByRole('button', { name: 'View', exact: true });
    await expect(view).toBeFocused();
    await view.press('Enter');
    await library.getByRole('menuitemradio', { name: 'List view' }).click();
    const table = library.getByRole('table');
    const bravo = table.getByRole('row', { name: /Fixture Bravo/ });
    await bravo.getByRole('button', { name: 'Open', exact: true }).click();
    const character = page.getByRole('combobox', { name: 'Choose character' });
    await expect(character).toHaveValue('fixture-bravo');

    await page.goBack();
    await expect(table).toBeVisible();
    const details = library.getByRole('complementary', { name: 'Details' });
    await expect(details.getByRole('heading', { name: 'Fixture Bravo' })).toBeVisible();
    await library.getByRole('button', { name: 'Details', exact: true }).click();
    await expect(details).toBeHidden();
    await table.getByRole('button', { name: /^Fixture Charlie/ }).click({ timeout: 5000 });
    const broken = details.getByRole('listitem').filter({ hasText: 'broken 2d' });
    await expect(broken.getByText('not a body')).toBeVisible();
    await expect(broken.getByRole('button')).toHaveCount(0);
    await details.getByRole('button', { name: 'Open character', exact: true }).click();
    await expect(character).toHaveValue('fixture-charlie');
  });
}
