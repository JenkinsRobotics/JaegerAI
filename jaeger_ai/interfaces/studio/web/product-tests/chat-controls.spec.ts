import { expect, test } from '@playwright/test';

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
  await page.getByRole('button', { name: 'New focus chat' }).click();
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
