import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Asset player passes the selected size to the virtual output at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const asset = { name: 'Fixture animation', path: 'assets/math/audit.math', kind: 'math', bytes: 12 };
    const requests: unknown[] = [];
    await page.route(url => url.pathname === '/assets', route => route.fulfill({ json: [asset] }));
    await page.route(url => url.pathname === '/players', route => {
      if (route.request().method() !== 'POST') return route.continue();
      requests.push(route.request().postDataJSON());
      if (requests.length === 1) return route.fulfill({ status: 409, json: { error: 'Fixture player unavailable.' } });
      return route.fulfill({ json: { id: 'fixture-player' } });
    });
    await page.goto('/#assets');
    const size = page.getByRole('combobox', { name: 'Player size' });
    for (const value of ['64', '128', '256', '512']) await selectAuditedOption(size, value);
    const play = page.getByRole('button', { name: /Fixture animation/ });
    await play.click();
    await expect(page.getByRole('alert')).toContainText('Fixture player unavailable.');
    await expect(size).toHaveValue('512');
    await play.click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'outputs');
    expect(requests).toEqual(Array(2).fill({ look: 'asset:' + asset.path, size: 512 }));
  });
}

for (const width of [390, 565, 1440]) {
  test(`Empty bitmap category can be selected explicitly at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route('**/texts', route => route.fulfill({ json: [] }));
    await page.goto('/#bitmaps');
    const empty = page.getByRole('button', { name: 'bitmap · 0', exact: true });
    await empty.click();
    const name = page.getByRole('textbox', { name: 'New bitmap name' });
    await expect(name).toBeEditable();
    await expect(name).toHaveValue('');
    await expect(page.getByRole('button', { name: 'Save bitmap', exact: true })).toHaveCount(0);
  });
}

for (const width of [390, 565, 1440]) {
  test(`Editors discard superseded file reads and protect new drafts at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const files = [
      { path: 'assets/mscripts/old.mscript', kind: 'mscript' },
      { path: 'assets/mscripts/current.mscript', kind: 'mscript' },
    ];
    // Let an old response finish even after cancellation to cover a reply that was already in flight.
    await page.addInitScript(() => {
      const read = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url = new URL(String(input), location.href);
        if (url.pathname !== '/texts/file' || !url.searchParams.get('path')?.endsWith('/old.mscript')) return read(input, init);
        const response = await read(input, { ...init, signal: undefined });
        const json = response.json.bind(response);
        response.json = async () => {
          const value = await json();
          Reflect.set(window, 'finishedOldReads', (Reflect.get(window, 'finishedOldReads') ?? 0) + 1);
          return value;
        };
        return response;
      };
    });
    let listReady = false;
    await page.route('**/texts', route => route.fulfill({ json: listReady ? files : [] }));
    const gates: (() => void)[] = [];
    const requested: string[] = [];
    await page.route('**/texts/file?*', async route => {
      const path = new URL(route.request().url()).searchParams.get('path')!;
      requested.push(path);
      if (path === files[0].path) await new Promise<void>(resolve => { gates.push(resolve); });
      await route.fulfill({ json: { text: path === files[0].path ? 'Old fixture' : 'Current fixture' } });
    });
    await page.goto('/#editors');
    const editor = page.locator('.robot-ui .tool-page');
    const report = [];
    const capture = async (state: string) => report.push({ route: 'editors', frame: '/', state, controls: await inventoryControls(editor) });
    await expect(editor.getByRole('button', { name: 'mscript · 0', exact: true })).toBeVisible();
    await capture('Editors with an empty library');
    for (const [kind, label] of [['bitmap', 'bitmap'], ['scene', 'scene'], ['mscript', 'mscript']]) {
      await editor.getByRole('button', { name: `${label} · 0`, exact: true }).click();
      await expect(editor.getByRole('textbox', { name: `New ${kind} name` })).toBeVisible();
    }
    await editor.getByRole('textbox', { name: 'New mscript name' }).fill('Disposable motion name');
    await editor.getByRole('button', { name: 'New', exact: true }).click();
    await expect(editor.getByRole('textbox', { name: 'assets/mscripts/disposable_motion_name.mscript' })).toBeVisible();
    listReady = true;
    await page.evaluate(() => sessionStorage.removeItem('agent-editor-draft-all'));
    await page.reload();
    const old = editor.getByRole('button', { name: /^old\.mscript/ });
    const current = editor.getByRole('button', { name: /^current\.mscript/ });
    const currentDraft = editor.getByRole('textbox', { name: files[1].path, exact: true });
    try {
      await old.click();
      await expect.poll(() => requested.length).toBe(1);
      await current.click();
      await expect(currentDraft).toHaveValue('Current fixture');
      gates[0]();
      await expect.poll(() => page.evaluate(() => Reflect.get(window, 'finishedOldReads'))).toBe(1);
      await expect(currentDraft).toHaveValue('Current fixture');
      await old.click();
      await expect.poll(() => requested.length).toBe(3);
      await currentDraft.fill('Unsent fixture edit');
      gates[1]();
      await expect.poll(() => page.evaluate(() => Reflect.get(window, 'finishedOldReads'))).toBe(2);
      await expect(currentDraft).toHaveValue('Unsent fixture edit');
    } finally {
      gates.forEach(release => release());
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) test(`bitmap painting works and persists at ${width}px`, async ({ page }, info) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width, height: 844 });
  await page.goto('/#bitmaps');
  const editor = page.locator('.page-body .tool-page');
  const filename = `audit_keyboard_pixels_${width}`;
  await editor.getByLabel('New bitmap name').fill(filename);
  await editor.getByRole('button', { name: 'New', exact: true }).click();
  const bitmap = editor.getByRole('group', { name: '16 by 16 bitmap' });
  const first = bitmap.getByRole('button', { name: 'Row 1, column 1', exact: true });
  const second = bitmap.getByRole('button', { name: 'Row 1, column 2', exact: true });
  const below = bitmap.getByRole('button', { name: 'Row 2, column 2', exact: true });
  await expect(bitmap.getByRole('button')).toHaveCount(256);
  await expect(bitmap.locator('button[tabindex="0"]')).toHaveCount(1);
  await first.focus();
  await first.press('Space');
  await expect(first).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('ArrowRight');
  await expect(second).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(second).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('ArrowDown');
  await expect(below).toBeFocused();
  await below.click();
  await expect(below).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('End');
  await expect(bitmap.getByRole('button', { name: 'Row 2, column 16', exact: true })).toBeFocused();
  await page.keyboard.press('Home');
  await expect(bitmap.getByRole('button', { name: 'Row 2, column 1', exact: true })).toBeFocused();

  const stroke = [1, 2, 3].map(column => bitmap.getByRole('button', { name: `Row 3, column ${column}`, exact: true }));
  await stroke[2].scrollIntoViewIfNeeded();
  const start = await stroke[0].boundingBox();
  const end = await stroke[2].boundingBox();
  expect(start && end).toBeTruthy();
  await page.mouse.move(start!.x + start!.width / 2, start!.y + start!.height / 2);
  await page.mouse.down();
  await page.mouse.move(end!.x + end!.width / 2, end!.y + end!.height / 2, { steps: 8 });
  await page.mouse.up();
  for (const pixel of stroke) await expect(pixel).toHaveAttribute('aria-pressed', 'true');

  if (width === 390) {
    const touchStroke = [1, 2, 3].map(column => bitmap.getByRole('button', { name: `Row 4, column ${column}`, exact: true }));
    await touchStroke[2].scrollIntoViewIfNeeded();
    const touch = await page.context().newCDPSession(page);
    try {
      for (const [index, pixel] of touchStroke.entries()) {
        const box = await pixel.boundingBox();
        expect(box).toBeTruthy();
        const x = box!.x + box!.width / 2;
        const y = box!.y + box!.height / 2;
        await touch.send('Input.dispatchTouchEvent', { type: index === 0 ? 'touchStart' : 'touchMove', touchPoints: [{ x, y }] });
      }
      await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    } finally {
      await touch.detach();
    }
    for (const pixel of touchStroke) await expect(pixel).toHaveAttribute('aria-pressed', 'true', { timeout: 2500 });
    stroke.push(...touchStroke);
  }

  await editor.getByRole('button', { name: 'Check', exact: true }).click();
  await expect(editor.getByRole('status')).toContainText('This file is sound.');
  await editor.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(editor.getByRole('status')).toContainText('Saved.');
  await page.reload();
  await editor.getByRole('button', { name: new RegExp(`^${filename}\\.json`) }).click();
  for (const pixel of [first, second, below, ...stroke]) await expect(pixel).toHaveAttribute('aria-pressed', 'true');

  await first.focus();
  const pixels = [];
  try {
    for (let row = 1; row <= 16; row++) {
      for (let column = 1; column <= 16; column++) {
        const pixel = bitmap.getByRole('button', { name: `Row ${row}, column ${column}`, exact: true });
        const before = await pixel.getAttribute('aria-pressed');
        await expect(pixel).toBeFocused();
        await page.keyboard.press('Space');
        const after = await pixel.getAttribute('aria-pressed');
        pixels.push({ route: 'bitmaps', width, row, column, before, after, passed: before !== after });
        expect(after).toBe(before === 'true' ? 'false' : 'true');
        if (column < 16) await page.keyboard.press('ArrowRight');
      }
      if (row < 16) {
        await page.keyboard.press('Home');
        await page.keyboard.press('ArrowDown');
      }
    }
  } finally {
    await info.attach('bitmap-pixel-results', { body: JSON.stringify(pixels), contentType: 'application/json' });
  }
});

test('scene editor validates, saves and opens a saved scene on stage', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 724 });
  await page.goto('/#scenes');
  const editor = page.locator('.page-body .tool-page');
  const name = editor.getByLabel('New scene name');
  const create = editor.getByRole('button', { name: 'New', exact: true });
  await name.fill('audit_stage_scene');
  await create.click();
  const scene = editor.getByRole('textbox', { name: 'scenes/audit_stage_scene.scene' });
  const check = editor.getByRole('button', { name: 'Check', exact: true });
  const save = editor.getByRole('button', { name: 'Save', exact: true });
  const stage = editor.getByRole('button', { name: 'Open on stage' });
  await stage.click();
  await expect(editor.getByRole('status')).toContainText('Save it first');
  await scene.fill('wait 999\n');
  await check.click();
  await expect(editor.getByRole('status')).toContainText('wait is 0 to');
  const refused = page.waitForResponse(response => response.url().endsWith('/texts/file') && response.request().method() === 'POST');
  await save.click();
  expect((await refused).ok()).toBe(false);
  await scene.fill('say This is a synthetic audit scene.\nwait 1\n');
  await check.click();
  await expect(editor.getByRole('status')).toContainText('This file is sound.');
  await save.click();
  await expect(editor.getByRole('status')).toContainText('Saved.');
  await stage.click();
  await expect(page.getByLabel('Scene steps')).toHaveValue('say This is a synthetic audit scene.\nwait 1\n');
});

test('motion editor keeps a cancelled draft and opens the saved script in a simulated player', async ({ page }) => {
  await page.goto('/#sequences');
  const editor = page.locator('.page-body .tool-page');
  const name = editor.getByLabel('New mscript name');
  const create = editor.getByRole('button', { name: 'New', exact: true });
  await name.fill('audit_motion');
  await create.click();
  const path = 'assets/mscripts/audit_motion.mscript';
  const draft = editor.getByRole('textbox', { name: path });
  const text = (await draft.inputValue()).replace('D[1.0]', 'D[2.0]');
  expect(text).toContain('WAIT D[2.0]');
  await draft.fill(text);
  await name.fill('discarded_motion');
  page.once('dialog', dialog => dialog.dismiss());
  await create.click();
  await expect(draft).toHaveValue(text);
  await editor.getByRole('button', { name: 'Check', exact: true }).click();
  await expect(editor.getByRole('status')).toContainText('This file is sound.');
  await editor.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(editor.getByRole('status')).toContainText('Saved.');
  await page.reload();
  await editor.getByRole('button', { name: /^audit_motion\.mscript/ }).click();
  await expect(draft).toHaveValue(text);
  await page.route('**/players', route => {
    if (route.request().method() !== 'POST') return route.continue();
    return route.fulfill({ json: { ok: true } });
  });
  const play = page.waitForRequest(request => request.url().endsWith('/players') && request.method() === 'POST');
  await editor.getByRole('button', { name: 'Play', exact: true }).click();
  expect((await play).postDataJSON()).toEqual({ look: `asset:${path}`, size: 256 });
  await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'outputs');
});

test('two New scene drafts cannot replace the first saved scene', async ({ page, context }) => {
  const second = await context.newPage();
  const filename = 'audit_same_scene';
  const path = `scenes/${filename}.scene`;
  const originals = ['say First saved audit scene.\n', 'say Unsaved second audit scene.\n'];
  for (const [index, tab] of [page, second].entries()) {
    await tab.goto('/#scenes');
    await tab.getByLabel('New scene name').fill(filename);
    await tab.getByRole('button', { name: 'New', exact: true }).click();
    await tab.getByRole('textbox', { name: path, exact: true }).fill(originals[index]);
  }
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: /^Saved\.$/ })).toBeVisible();
  await second.getByRole('textbox', { name: path, exact: true }).fill('');
  await second.reload();
  const secondDraft = second.getByRole('textbox', { name: path, exact: true });
  await expect(secondDraft).toHaveValue('');
  await second.getByRole('button', { name: 'Open on stage', exact: true }).click();
  await expect(second.getByRole('status').filter({ hasText: 'Save it first' })).toBeVisible();
  await secondDraft.fill(originals[1]);
  const attemptedSave = second.waitForResponse(response => response.url().endsWith('/texts/file') && response.request().method() === 'POST');
  await second.getByRole('button', { name: 'Save', exact: true }).click();
  expect((await attemptedSave).status()).toBe(409);
  await expect(second.getByRole('status').filter({ hasText: 'already exists' })).toBeVisible();
  await expect(secondDraft).toHaveValue(originals[1]);
  const file = await page.request.get(`/texts/file?path=${encodeURIComponent(path)}`);
  expect((await file.json()).text).toBe(originals[0]);

  const revised = 'say Intentional revision from the original editor.\n';
  await page.getByRole('textbox', { name: path, exact: true }).fill(revised);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: /^Saved\.$/ })).toBeVisible();
  const edited = await page.request.get(`/texts/file?path=${encodeURIComponent(path)}`);
  expect((await edited.json()).text).toBe(revised);
});
