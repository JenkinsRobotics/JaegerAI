import { test, expect } from '@playwright/test';

test('shared scenes follow live work, approvals, stop and connection loss', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'reduced'));
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let offline = false;
  await page.route('**/v1/office/state', async (route) => {
    if (offline) {
      await route.fulfill({ status: 503, body: 'offline' });
      return;
    }
    const response = await route.fetch();
    const office = await response.json();
    for (const desk of office.rosterDesks) {
      desk.state = desk.id === 'creator' ? 'needs_you' : desk.id === 'ops' ? 'estop' : 'working';
      desk.currentTask = desk.id === 'researcher' ? 'Research the workspace documentation' : 'Implement the feature';
    }
    office.agents = office.rosterDesks.map((desk: { id: string }) => ({
      id: desk.id,
      activity: desk.id === 'researcher' ? 'reading' : 'typing',
    }));
    await route.fulfill({ json: office });
  });
  await page.goto('/#ai-office');
  const frame = page.frameLocator('iframe[title="Live Office"]');
  await expect(frame.locator('.office-scene-canvas[data-ready="true"]').first()).toBeVisible();
  await frame.getByText('Rooms + HQ', { exact: true }).click();
  await expect(frame.locator('.office-scene-legend')).toContainText('At the computer');
  await expect(frame.locator('.office-scene-legend')).toContainText('Researching');
  await expect(frame.locator('.office-scene-legend')).toContainText('Waiting for you');
  await expect(frame.locator('.office-scene-legend')).toContainText('Stopped');
  await frame.getByLabel('Office motion').selectOption('reduced');
  await expect(frame.locator('.office-scene').first()).toHaveAttribute('data-motion', 'reduced');
  await page.screenshot({ path: '/tmp/jaeger-ai-office-live-scenes.png' });
  await frame.locator('.office-scene-legend').getByRole('button', { name: /Coder/ }).click();
  await expect(frame.locator('.lo-inspector.open')).toBeVisible();
  offline = true;
  await expect(frame.getByRole('status').filter({ hasText: 'Office connection lost' })).toBeVisible({ timeout: 15000 });
  await expect(frame.locator('.office-scene-legend')).toContainText('Connection lost');
  expect(errors).toEqual([]);
});

test('motion preference survives reload and honors a reduced-motion system', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/#ai-office');
  const frame = page.frameLocator('iframe[title="Live Office"]');
  await frame.getByLabel('Office motion').selectOption('off');
  await page.reload();
  await expect(frame.getByLabel('Office motion')).toHaveValue('off');
  await expect(frame.locator('.office-scene-canvas[data-ready="true"]').first()).toBeVisible();
  const rooms = frame.locator('.lo-agent-widget');
  await rooms.last().scrollIntoViewIfNeeded();
  await expect(rooms.last().locator('canvas')).toBeVisible();
  await expect(rooms.first().locator('canvas')).toHaveCount(0);
  await rooms.first().scrollIntoViewIfNeeded();
  await expect(rooms.first().locator('.office-scene-canvas[data-ready="true"]')).toBeVisible();
});

test('an unavailable 3D renderer keeps the Office usable with labeled illustrations', async ({ page }) => {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (kind: string, ...args: unknown[]) {
      if (kind.startsWith('webgl')) return null;
      return Reflect.apply(original, this, [kind, ...args]);
    } as typeof original;
  });
  await page.goto('/#ai-office');
  const frame = page.frameLocator('iframe[title="Live Office"]');
  await expect(frame.getByText('Static preview · 3D unavailable').first()).toBeVisible();
  await expect(frame.getByRole('button', { name: 'New Task', exact: true })).toBeVisible();
  await frame.getByRole('button', { name: 'New Task', exact: true }).click();
  await expect(frame.getByPlaceholder(/Describe a concrete task/)).toBeVisible();
});
