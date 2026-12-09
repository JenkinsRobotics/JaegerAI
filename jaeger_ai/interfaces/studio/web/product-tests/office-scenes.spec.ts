import { expect, nativeFeature, test } from './audit-fixture';

test('Office dispatch reads a real file and persists the tool-derived research receipt', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'reduced'));
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const researcher = frame.getByRole('region', { name: 'Office agents' }).getByRole('button', { name: /^Researcher/ });
  const room = frame.getByRole('complementary', { name: 'Selected agent' });
  await researcher.click();
  await frame.getByRole('button', { name: 'New Task', exact: true }).click();
  await frame.getByLabel('New task title').fill('Research office-brief.txt and report the verified receipt');
  await frame.getByLabel('Target specialist').selectOption('researcher');
  await frame.getByRole('button', { name: 'Dispatch', exact: true }).click();
  await expect(researcher).toContainText('Library', { timeout: 20000 });
  const getResearcher = async () => {
    const response = await page.request.get('/v1/office/state');
    expect(response.ok()).toBe(true);
    return (await response.json()).rosterDesks.find((desk: { id: string }) => desk.id === 'researcher');
  };
  const active = await getResearcher();
  expect(active.agentId).toBeTruthy();
  await frame.getByLabel('Render style').selectOption('illustrated');
  await expect(room.locator('img[data-frame="reading"]')).toBeVisible();
  await frame.getByLabel('Office theme').selectOption('observatory');
  await expect(frame.getByAltText('Observatory Command overview')).toBeVisible();
  await expect(room.locator('img[data-frame="archivist"]')).toBeVisible();
  await expect(room.getByText('Observatory archivist', { exact: true })).toBeVisible();
  await expect(researcher).toContainText('Library');
  expect((await getResearcher()).agentId).toEqual(active.agentId);
  await page.screenshot({ path: '/tmp/jaeger-observatory-illustrated.png' });
  await frame.getByLabel('Render style').selectOption('standard');
  const floor = frame.getByRole('region', { name: 'Office floor plan' });
  await expect(floor.locator('[data-theme="observatory"] .office-scene-canvas[data-ready="true"]')).toBeVisible();
  await expect(room.locator('[data-theme="observatory"] canvas')).toBeVisible();
  await page.screenshot({ path: '/tmp/jaeger-observatory-3d.png' });
  const canvas = floor.locator('canvas');
  const initialCanvas = await canvas.elementHandle();
  await frame.getByLabel('Render style').selectOption('pixel');
  expect(await canvas.evaluate((node, original) => node === original, initialCanvas)).toBe(true);
  const proof = room.locator('.lo-recent-item').filter({ hasText: /OBSERVATORY-[0-9a-f]{32}/ }).first();
  await expect(proof).toBeVisible({ timeout: 30000 });
  const receipt = (await proof.innerText()).match(/OBSERVATORY-[0-9a-f]{32}/)![0];
  const board = await page.request.get('/v1/autonomy/board');
  expect(board.ok()).toBe(true);
  expect(await board.text()).toContain(receipt);
  await page.reload();
  await expect(frame.getByLabel('Office theme')).toHaveValue('observatory');
  await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
  await expect(proof).toContainText(receipt);
});

test('pixel is a style of the same scene and motion rules persist through Gateway', async ({ page }) => {
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const scene = frame.locator('.office-scene').first();
  const canvas = scene.locator('canvas');
  await expect(canvas).toBeVisible();
  const original = await canvas.elementHandle();
  const width = await canvas.evaluate((node: HTMLCanvasElement) => node.width);
  await frame.getByLabel('Render style').selectOption('pixel');
  await expect(scene).toHaveAttribute('data-style', 'pixel');
  await expect(canvas).toHaveCSS('image-rendering', 'pixelated');
  expect(await canvas.evaluate((node, old) => node === old, original)).toBe(true);
  expect(await canvas.evaluate((node: HTMLCanvasElement) => node.width)).toBeLessThan(width);

  await frame.getByText('Settings', { exact: true }).click();
  await frame.getByText('Customize motion', { exact: true }).click();
  await frame.getByRole('combobox', { name: 'What', exact: true }).selectOption('coder', { timeout: 15000 });
  await frame.getByRole('combobox', { name: 'Why', exact: true }).selectOption('queued');
  await frame.getByRole('combobox', { name: 'How', exact: true }).selectOption('slow-walk-to-front');
  await frame.getByRole('button', { name: 'Save rule' }).click();
  await expect(frame.getByText('Motion rule saved.')).toBeVisible();
  const response = await page.request.get('/v1/office/presets');
  expect(response.ok()).toBe(true);
  const { active_id, presets } = await response.json();
  expect(presets.find((p: { id: string }) => p.id === active_id).agent_motion.coder.queued).toBe('slow-walk-to-front');

  await page.reload();
  await expect(frame.getByLabel('Render style')).toHaveValue('pixel');
  await frame.getByText('Settings', { exact: true }).click();
  await frame.getByText('Customize motion', { exact: true }).click();
  await frame.getByRole('combobox', { name: 'What', exact: true }).selectOption('coder', { timeout: 15000 });
  await frame.getByRole('combobox', { name: 'Why', exact: true }).selectOption('queued');
  await expect(frame.getByRole('combobox', { name: 'How', exact: true })).toHaveValue('slow-walk-to-front');
});

test('Team & budgets retains administrative controls without a second floorplan', async ({ page }) => {
  await page.goto('/#ai-roster');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await expect(frame.getByText('Agent Inspector', { exact: true })).toBeVisible();
  await expect(frame.getByRole('button', { name: 'Run Step' })).toBeVisible();
  await expect(frame.getByRole('button', { name: 'Minecraft Peek' })).toBeVisible();
  await expect(frame.getByLabel('Interactive Jaeger Virtual Office floorplan')).toHaveCount(0);
});

test('a real peer reply creates a handoff on the shared floor and the table can move in place', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'reduced'));
  await page.goto('/#ai-office');
  const origin = new URL(page.url()).origin;
  const sent = await page.request.post('/v1/agents/messages', { headers: { Origin: origin }, data: {
    from_agent: 'coder', to_agent: 'researcher', body: 'Can you review the isolated Office test result?',
  } });
  expect(sent.ok()).toBe(true);
  const stored = await sent.json();
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const agents = frame.getByRole('region', { name: 'Office agents' });
  const researcher = agents.getByRole('button', { name: /^Researcher/ });
  await expect(researcher).toContainText('1 unread');
  await expect(researcher).not.toContainText('Meeting table');
  const reply = await page.request.post(`/v1/agents/messages/${stored.message.message_id}/ack`, { headers: { Origin: origin }, data: {
    acked_by: 'researcher', reply_body: 'Yes, I have the test result.',
  } });
  expect(reply.ok()).toBe(true);
  await expect(researcher).toContainText('Meeting table');
  await expect(agents.getByRole('button', { name: /^Coder/ })).toContainText('Meeting table');
  const canvas = frame.locator('.office-scene-canvas[data-ready="true"] canvas').first();
  const original = await canvas.elementHandle();
  const before = await canvas.screenshot();
  await frame.getByLabel('Meeting table').selectOption('east');
  expect((await canvas.screenshot()).equals(before)).toBe(false);
  await page.screenshot({ path: '/tmp/jaeger-connected-office.png' });
  await frame.getByLabel('Render style').selectOption('pixel');
  expect(await canvas.evaluate((node, old) => node === old, original)).toBe(true);
  await expect(researcher).toContainText('Meeting table');
  await page.screenshot({ path: '/tmp/jaeger-connected-office-pixel.png' });
});

test('shared scenes follow live work, approvals, stop and connection loss', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'reduced'));
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let offline = false;
  await page.route('**/v1/office/state', async (route) => {
    try {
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
    } catch {
      // Ignore in-flight poll disposed during navigation or teardown.
    }
  });
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const agents = frame.getByRole('region', { name: 'Office agents' });
  await expect(frame.locator('.office-scene-canvas[data-ready="true"]').first()).toBeVisible();
  await expect(agents).toContainText('At the computer');
  await expect(agents).toContainText('Researching');
  await expect(agents).toContainText('Waiting for you');
  await expect(agents).toContainText('Stopped');
  await frame.getByText('Settings', { exact: true }).click();
  await frame.getByLabel('Office motion').selectOption('reduced');
  await frame.getByText('Settings', { exact: true }).click();
  await expect(frame.locator('.office-scene').first()).toHaveAttribute('data-motion', 'reduced');
  await agents.getByRole('button', { name: /^Coder/ }).click();
  await expect(frame.locator('.lo-inspector-inner')).toHaveAttribute('data-agent', 'coder');
  await page.screenshot({ path: '/tmp/jaeger-office-unified-3d.png' });
  offline = true;
  await expect(frame.getByRole('status').filter({ hasText: 'Office connection lost' })).toBeVisible({ timeout: 15000 });
  await expect(agents).toContainText('Connection lost');
  expect(errors).toEqual([]);
});

test('motion preference survives reload and honors a reduced-motion system', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await frame.getByText('Settings', { exact: true }).click();
  await frame.getByLabel('Office motion').selectOption('off');
  await page.reload();
  await frame.getByText('Settings', { exact: true }).click();
  await expect(frame.getByLabel('Office motion')).toHaveValue('off');
  await frame.getByText('Settings', { exact: true }).click();
  await expect(frame.locator('.office-scene')).toHaveCount(2);
  const floor = frame.getByRole('region', { name: 'Office floor plan' }).locator('canvas');
  const room = frame.getByRole('complementary', { name: 'Selected agent' }).locator('canvas');
  await expect(floor).toBeVisible();
  await expect(room).toBeVisible();
  const original = await floor.elementHandle();
  await frame.getByRole('region', { name: 'Office agents' }).getByRole('button', { name: /^Creator/ }).click();
  await expect(frame.locator('.lo-inspector-inner')).toHaveAttribute('data-agent', 'creator');
  expect(await floor.evaluate((node, old) => node === old, original)).toBe(true);
  await page.reload();
  await expect(frame.locator('.lo-inspector-inner')).toHaveAttribute('data-agent', 'creator');
});

test('the permanently merged layout stacks the selected room below HQ at narrow widths', async ({ page }) => {
  await page.setViewportSize({ width: 520, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.office.render-style', 'illustrated'));
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const floor = frame.getByRole('region', { name: 'Office floor plan' });
  const room = frame.getByRole('complementary', { name: 'Selected agent' });
  const agents = frame.getByRole('region', { name: 'Office agents' });
  await expect(floor).toBeVisible();
  await agents.getByRole('button', { name: /^Researcher/ }).click();
  await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
  const floorBox = await floor.boundingBox();
  const roomBox = await room.boundingBox();
  expect(roomBox!.y).toBeGreaterThanOrEqual(floorBox!.y + floorBox!.height);
  expect(Math.abs(floorBox!.x - roomBox!.x)).toBeLessThan(2);
  await expect(frame.getByRole('tab', { name: /HQ|Agent rooms/ })).toHaveCount(0);
});

test('a failed 3D renderer never substitutes 2D art unless the user selects it', async ({ page }) => {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (kind: string, ...args: unknown[]) {
      if (kind.startsWith('webgl')) return null;
      return Reflect.apply(original, this, [kind, ...args]);
    } as typeof original;
  });
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await expect(frame.getByText('3D unavailable. Choose Sprite Floor or Illustrated.').first()).toBeVisible();
  await expect(frame.locator('.office-scene img')).toHaveCount(0);
  await frame.getByRole('combobox', { name: 'Render style' }).selectOption('illustrated');
  await expect(frame.getByAltText('Original Office overview')).toBeVisible();
  await expect(frame.locator('.office-scene canvas')).toHaveCount(0);
  await expect(frame.getByRole('button', { name: 'New Task', exact: true })).toBeVisible();
  await frame.getByRole('button', { name: 'New Task', exact: true }).click();
  await expect(frame.getByPlaceholder(/Describe a concrete task/)).toBeVisible();
});

test('Sprite Floor restores the true 2D canvas, view controls and Pixel without WebGL', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.office.render-style', 'sprites');
    localStorage.setItem('jaeger.office.motion', 'reduced');
    const getContext = HTMLCanvasElement.prototype.getContext;
    (window as Window & { webglRequests?: number }).webglRequests = 0;
    HTMLCanvasElement.prototype.getContext = function (kind: string, ...args: unknown[]) {
      if (kind.startsWith('webgl')) {
        (window as Window & { webglRequests?: number }).webglRequests!++;
        return null;
      }
      return Reflect.apply(getContext, this, [kind, ...args]);
    } as typeof getContext;
  });
  await page.goto('/#ai-office');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const floor = frame.getByRole('region', { name: 'Office floor plan' });
  const canvas = floor.getByLabel('Animated sprite floor');
  await expect(floor.locator('.office-sprite-surface')).toHaveAttribute('data-ready', 'true');
  expect(await canvas.evaluate(() => (window as Window & { webglRequests?: number }).webglRequests)).toBe(0);
  const before = await canvas.screenshot({ path: '/tmp/jaeger-sprite-floor.png' });
  const box = (await canvas.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 54, box.y + box.height / 2 + 22, { steps: 5 });
  await page.mouse.up();
  expect((await canvas.screenshot()).equals(before)).toBe(false);
  await floor.getByRole('button', { name: 'Reset sprite view' }).click();
  await floor.getByRole('button', { name: 'Zoom sprite floor in' }).click();
  await expect(floor.getByRole('button', { name: 'Reset sprite view' })).toHaveText('115%');
  await floor.getByRole('button', { name: 'Pet Pixel' }).click();
  await expect(floor.getByRole('status')).toHaveText('Pixel purrs.');
  await frame.getByRole('region', { name: 'Office agents' }).getByRole('button', { name: /^Researcher/ }).click();
  const room = frame.getByRole('complementary', { name: 'Selected agent' });
  await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
  await frame.getByLabel('Render style').selectOption('illustrated');
  await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
  await frame.getByLabel('Render style').selectOption('sprites');
  await expect(floor.locator('.office-sprite-surface')).toHaveAttribute('data-ready', 'true');
  expect(await canvas.evaluate(() => (window as Window & { webglRequests?: number }).webglRequests)).toBe(0);
});

test('Illustrated switches original room art by task without a WebGL canvas or a flash back into 3D', async ({ page }) => {
  let releaseRenderer!: () => void;
  let researching = true;
  const gated = new Promise<void>((resolve) => { releaseRenderer = resolve; });
  await page.route('**/assets/scene-*.js', async (route) => { await gated; await route.continue(); });
  await page.route('**/v1/office/state', async (route) => {
    try {
      const upstream = await route.fetch();
      const state = await upstream.json();
      state.rosterDesks = state.rosterDesks.map((desk: { id: string }) => ({
        ...desk, state: ['coder', 'ops'].includes(desk.id) || (researching && desk.id === 'researcher') ? 'working' : 'idle',
      }));
      state.agents = [
        { id: 'jaeger', activity: 'dreaming' },
        { id: 'coder', activity: 'typing', currentTool: 'write_file' },
        { id: 'ops', activity: 'typing', currentTool: 'write_file' },
        { id: 'researcher', activity: researching ? 'reading' : 'idle', currentTool: researching ? 'read_file' : null },
      ];
      await route.fulfill({ json: state });
    } catch {
      // Ignore in-flight poll disposed during page.reload() or test teardown.
    }
  });
  try {
    await page.goto('/#ai-office');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await expect(frame.getByText('Loading 3D scene…').first()).toBeVisible();
    await expect(frame.locator('.office-scene img')).toHaveCount(0);
    await frame.getByRole('combobox', { name: 'Render style' }).selectOption('illustrated');
    const agents = frame.getByRole('region', { name: 'Office agents' });
    const room = frame.getByRole('complementary', { name: 'Selected agent' });
    const overview = frame.getByAltText('Original Office overview');
    await expect(overview).toBeVisible();
    const rendered = [
      [/^Coder/, /room-coder\.jpg$/],
      [/^Ops/, /frames\/ops-working\.jpg$/],
      [/^Researcher/, /frames\/researcher-reading\.jpg$/],
      [/^Jaeger/, /frames\/chief-dreaming\.jpg$/],
      [/^Creator/, /room-creator\.jpg$/],
    ] as const;
    for (const [name, src] of rendered) {
      await agents.getByRole('button', { name }).click();
      const art = room.locator('.office-scene-art');
      await expect(art).toHaveAttribute('src', src);
      await expect.poll(() => art.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(0);
      await expect(overview).toBeVisible();
    }
    await agents.getByRole('button', { name: /^Researcher/ }).click();
    await expect(frame.locator('.office-scene canvas')).toHaveCount(0);
    await page.screenshot({ path: '/tmp/jaeger-office-unified-illustrated.png' });
    researching = false;
    await expect(room.locator('.office-scene-art')).toHaveAttribute('src', /room-researcher\.jpg$/);
    await page.reload();
    await expect(frame.getByRole('combobox', { name: 'Render style' })).toHaveValue('illustrated');
    await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
    await frame.getByRole('combobox', { name: 'Render style' }).selectOption('standard');
    await expect(frame.locator('.office-scene img')).toHaveCount(0);
    releaseRenderer();
    await expect(frame.locator('.office-scene-canvas[data-ready="true"]').first()).toBeVisible({ timeout: 30000 });
    await expect(room.getByRole('heading', { name: 'Researcher' })).toBeVisible();
    await expect(frame.locator('.office-scene img')).toHaveCount(0);
  } finally {
    releaseRenderer();
  }
});
