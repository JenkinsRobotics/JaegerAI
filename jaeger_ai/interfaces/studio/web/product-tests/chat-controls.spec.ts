import { expect, inventoryControls, openShellMenu, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`the section rail visibly expands and collapses at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#chat');
    const show = page.getByRole('button', { name: 'Show section names', exact: true });
    const hide = page.getByRole('button', { name: 'Show icons only', exact: true });
    const section = page.getByRole('button', { name: 'Agents section', exact: true });
    const label = section.locator('.nx-label');
    const main = page.locator('.nx-main');
    const report: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }[] = [];
    if (width <= 680) {
      await expect(show).toBeHidden();
      const more = page.getByRole('button', { name: 'More sections', exact: true });
      await more.click();
      const sheet = page.getByRole('dialog', { name: 'All sections and controls', exact: true });
      await expect(sheet).toBeVisible();
      const sheetBounds = (await sheet.boundingBox())!;
      expect(sheetBounds.x + sheetBounds.width).toBeLessThanOrEqual(width);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
      report.push({ route: 'chat', frame: '/', state: 'dialog: compact section controls', controls: await inventoryControls(sheet) });
      await page.keyboard.press('Escape');
      await expect(sheet).toBeHidden();
      await section.click();
      const flyout = page.getByLabel('Section pages').filter({ visible: true });
      await expect(flyout.getByRole('button', { name: 'Team & budgets', exact: true })).toBeVisible();
      const panel = (await flyout.boundingBox())!;
      expect(panel.x + panel.width).toBeLessThanOrEqual(width);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
      await page.keyboard.press('Escape');
      await openShellMenu(page, 'Jaeger');
      const menu = page.getByRole('dialog', { name: 'Jaeger', exact: true });
      await expect(menu).toBeVisible();
      const menuBounds = (await menu.boundingBox())!;
      expect(menuBounds.x + menuBounds.width).toBeLessThanOrEqual(width);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
      await page.keyboard.press('Escape');
      const destination = await page.locator('[data-studio-route]').getAttribute('data-studio-route');
      expect(destination).toBe('ai-office');
      report.push({ route: destination!, frame: '/', state: 'pane: compact section pill bar', controls: await inventoryControls(page.locator('.nx-tray')) });
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
      return;
    }
    await expect(label).toBeHidden();
    const originalWidth = (await main.boundingBox())!.width;
    await show.click();
    await expect(hide).toHaveAttribute('aria-expanded', 'true');
    await expect(label).toBeVisible({ timeout: 2500 });
    report.push({ route: 'chat', frame: '/', state: 'pane: section rail with names', controls: await inventoryControls(page.locator('.nx-tray')) });
    if (width < 760) expect((await main.boundingBox())!.width).toBe(originalWidth);
    await section.click();
    const flyout = page.getByLabel('Section pages').filter({ visible: true });
    await expect(flyout.getByRole('button', { name: 'Team & budgets', exact: true })).toBeVisible();
    const panel = (await flyout.boundingBox())!;
    expect(panel.x + panel.width).toBeLessThanOrEqual(width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    await page.keyboard.press('Escape');
    await openShellMenu(page, 'Jaeger');
    const menu = page.getByRole('dialog', { name: 'Jaeger', exact: true });
    await expect(menu).toBeVisible();
    const menuBounds = (await menu.boundingBox())!;
    expect(menuBounds.x + menuBounds.width).toBeLessThanOrEqual(width);
    await page.keyboard.press('Escape');
    const destination = await page.locator('[data-studio-route]').getAttribute('data-studio-route');
    expect(destination).toBe('ai-office');
    report.push({ route: destination!, frame: '/', state: 'pane: section rail with names', controls: await inventoryControls(page.locator('.nx-tray')) });
    await hide.click();
    await expect(show).toHaveAttribute('aria-expanded', 'false');
    await expect(label).toBeHidden();
    expect((await main.boundingBox())!.width).toBe(originalWidth);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('exercise the chat shell, history filters and menu controls in isolation', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '1'));
  await page.goto('/#chat');

  await page.getByRole('button', { name: 'Show section names', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Show icons only', exact: true })).toHaveAttribute('aria-expanded', 'true');
  await page.getByRole('button', { name: 'Show icons only', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Show section names', exact: true })).toHaveAttribute('aria-expanded', 'false');

  const focus = page.getByRole('button', { name: /^Focus threads/ });
  await expect(focus).toHaveAttribute('aria-expanded', 'true');
  await focus.click();
  await expect(focus).toHaveAttribute('aria-expanded', 'false');
  await focus.click();
  const search = page.getByRole('searchbox', { name: 'Search conversations' });
  const coder = page.getByRole('list', { name: 'Agent direct messages' }).getByRole('button', { name: /^Coder/ });
  await expect(coder).toBeVisible();
  await search.fill('no matching audit chat');
  await expect(coder).toBeHidden();
  await search.clear();
  await expect(coder).toBeVisible();

  await page.getByRole('button', { name: 'Show the bottom tray' }).click();
  await expect(page.getByRole('region', { name: 'Bottom tray' })).toBeVisible();
  await page.getByRole('button', { name: 'Hide the bottom tray' }).click();
  await expect(page.getByRole('region', { name: 'Bottom tray' })).toBeHidden();

  const newView = page.getByRole('button', { name: 'New chat or view' });
  await newView.click();
  await expect(page.getByRole('dialog', { name: 'New chat or view' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'New chat or view' })).toBeHidden();
  await expect(newView).toBeFocused();

  for (const menu of ['Context', 'Jaeger']) {
    await page.getByRole('button', { name: menu, exact: true }).click();
    await expect(page.getByRole('dialog', { name: menu, exact: true })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: menu, exact: true })).toBeHidden();
  }
});

test('create, rename, pin, group, reopen and delete an isolated focus thread', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('nx-shell-jaeger-agent-dock', '1'));
  await page.goto('/#chat');
  const newMenu = page.getByRole('button', { name: 'New chat or view' });
  await newMenu.click();
  await page.getByRole('dialog', { name: 'New chat or view' }).getByRole('button', { name: 'New focus chat' }).click();
  const threads = page.getByRole('navigation', { name: 'Focus threads' });
  const current = threads.locator('.history-open[aria-current=page]');
  await expect(current).toBeVisible();
  await current.locator('..').getByRole('button', { name: /^Options for / }).click();
  await page.getByRole('menuitem', { name: 'Rename' }).click();
  const name = 'UI audit focus thread';
  const editor = threads.getByRole('textbox', { name: 'Chat name' });
  await editor.fill(name);
  await editor.press('Enter');

  const options = threads.getByRole('button', { name: `Options for ${name}` });
  await options.click();
  await page.getByRole('menuitem', { name: 'Pin', exact: true }).click();
  await options.click();
  await page.getByRole('menuitem', { name: 'Unpin', exact: true }).click();
  await options.click();
  const group = page.getByRole('textbox', { name: 'New group' });
  await group.fill('UI audit group');
  await group.press('Enter');
  await expect(threads.getByText('UI audit group', { exact: true })).toBeVisible();
  const groupRow = threads.locator('[data-group="folder:UI audit group"] .history-row').filter({
    has: page.getByRole('button', { name: `Options for ${name}`, exact: true }),
  });
  const recent = threads.locator('[data-group="recent"]');
  await groupRow.dragTo(recent.getByText('Recent', { exact: true }));
  await expect(recent.getByRole('button', { name: `Options for ${name}` })).toBeVisible();
  await options.click();
  await group.fill('UI audit group');
  await group.press('Enter');
  await options.click();
  await expect(page.getByRole('menuitemradio', { name: 'UI audit group' })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('menuitem', { name: 'No group', exact: true }).click();
  await expect(threads.getByText('UI audit group', { exact: true })).toBeHidden();

  await newMenu.click();
  await page.getByRole('button', { name: 'Close all chat tabs' }).click();
  await expect(page.getByLabel('Message the agent')).toBeHidden();
  await threads.getByRole('button', { name: new RegExp(`^${name}`) }).click();
  await expect(page.getByLabel('Message the agent')).toBeVisible();

  await options.click();
  await page.getByRole('menuitem', { name: 'Delete permanently' }).click();
  await page.keyboard.press('Escape');
  await expect(options).toBeFocused();
  await options.click();
  await page.getByRole('menuitem', { name: 'Delete permanently' }).click();
  await page.getByRole('menuitem', { name: 'Delete for good? Press again' }).click();
  await expect(options).toBeHidden();
});

test('chat side views and pane resize controls respond and persist on reload', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agent-avatar-visible', '0'));
  await page.goto('/#chat');
  await page.getByRole('button', { name: 'Show activity', exact: true }).click();
  const activity = page.getByRole('region', { name: 'Activity', exact: true });
  await activity.getByRole('searchbox', { name: 'Search activity' }).fill('audit filter');
  const filter = activity.getByRole('combobox', { name: 'Activity filter' });
  for (const value of ['Tools', 'Files', 'Commands', 'Errors', 'All']) {
    await filter.selectOption(value);
    await expect(filter).toHaveValue(value);
  }

  const divider = page.getByRole('separator', { name: 'Resize Conversation and Activity' });
  await expect(divider).toHaveAttribute('aria-valuenow', '50');
  await divider.press('ArrowRight');
  await expect(divider).toHaveAttribute('aria-valuenow', '53');
  const box = await divider.boundingBox();
  if (!box) throw new Error('Pane divider is outside the layout');
  const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await page.mouse.move(point.x, point.y);
  await page.mouse.down();
  await page.mouse.move(point.x + 90, point.y, { steps: 4 });
  await page.mouse.up();
  const size = await divider.getAttribute('aria-valuenow');
  expect(Number(size)).toBeGreaterThan(53);
  await page.reload();
  await expect(divider).toHaveAttribute('aria-valuenow', size!);
  await page.getByRole('button', { name: 'Hide activity', exact: true }).click();
  await expect(activity).toBeHidden();

  const menu = page.getByRole('button', { name: 'New chat or view' });
  await menu.click();
  const workspace = page.getByRole('dialog', { name: 'New chat or view' }).getByRole('button', { name: 'Workspace', exact: true });
  await workspace.click();
  await expect(workspace).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('region', { name: 'Workspace', exact: true })).toBeVisible();
});
