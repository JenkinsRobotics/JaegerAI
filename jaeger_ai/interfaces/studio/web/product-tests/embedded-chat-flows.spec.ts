import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const route of ['ai-chat', 'ai-droid']) for (const width of [390, 565, 1440]) {
  const surface = route === 'ai-droid' ? ' on ai-droid' : '';
  test(`Embedded chat queues files intact and reports rejected Stop${surface} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.webui.predictions', 'off');
    });
    const submitted: Array<Record<string, any>> = [];
    const steered: unknown[] = [];
    const stopped: unknown[] = [];
    await page.route(url => /\/v1\/sessions\/[^/]+\/queue$/.test(url.pathname), request =>
      request.fulfill({ json: { ok: true, active: true, queue: [] } }));
    await page.route(url => /\/v1\/sessions\/[^/]+\/runs$/.test(url.pathname), request => {
      const body = request.request().postDataJSON();
      submitted.push(body);
      return request.fulfill({ json: { ok: true, request_id: body.request_id,
        queue: [{ request_id: body.request_id, prompt: body.prompt }] } });
    });
    await page.route(url => /\/v1\/sessions\/[^/]+\/steer$/.test(url.pathname), request => {
      steered.push(request.request().postDataJSON());
      return request.fulfill({ json: { ok: true, steered: true } });
    });
    await page.route(url => /\/v1\/sessions\/[^/]+\/cancel$/.test(url.pathname), request => {
      stopped.push(request.request().postDataJSON());
      if (stopped.length === 1) return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture Stop was rejected. Try again.' } });
      if (stopped.length === 2) return request.fulfill({ json: { ok: true, cancelled: false, message: 'No active run.' } });
      return request.fulfill({ json: { ok: true, cancelled: true } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const view = nativeFeature(page);
    const form = view.locator('form').filter({ has: page.getByRole('textbox', { name: 'Message Jaeger' }) });
    const composer = form.getByRole('textbox', { name: 'Message Jaeger' });
    const steer = form.getByRole('button', { name: 'Steer', exact: true });
    const queue = form.getByRole('button', { name: 'Queue', exact: true });
    const stop = form.getByRole('button', { name: 'Stop', exact: true });
    const frame = await form.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(form) });
    await expect(stop).toBeEnabled();
    await composer.fill('Use the fixture evidence.');
    await expect(steer).toBeEnabled();
    await capture('Embedded chat text-only steer');
    await steer.click();
    await expect.poll(() => steered).toEqual([{ prompt: 'Use the fixture evidence.' }]);
    const picker = page.waitForEvent('filechooser');
    await form.getByRole('button', { name: 'Attach files or images' }).click();
    await (await picker).setFiles([
      { name: 'remove-me.txt', mimeType: 'text/plain', buffer: Buffer.from('Drop this fixture.') },
      { name: 'keep-me.txt', mimeType: 'text/plain', buffer: Buffer.from('Synthetic audit evidence.') },
    ]);
    await form.getByRole('button', { name: 'Remove file remove-me.txt', exact: true }).click();
    await expect(form.getByRole('button', { name: 'Remove file keep-me.txt', exact: true })).toBeVisible();
    await composer.fill('Use the attached fixture.');
    await expect(steer).toBeDisabled({ timeout: 4500 });
    await capture('Embedded chat attachment ready to queue');
    await composer.press('Alt+Enter');
    await expect(composer).toHaveValue('Use the attached fixture.');
    expect(steered).toHaveLength(1);
    await form.getByRole('button', { name: 'Remove file keep-me.txt', exact: true }).click();
    await expect(steer).toBeEnabled();
    const replacement = page.waitForEvent('filechooser');
    await form.getByRole('button', { name: 'Attach files or images' }).click();
    await (await replacement).setFiles({ name: 'keep-me.txt', mimeType: 'text/plain', buffer: Buffer.from('Synthetic audit evidence.') });
    await expect(steer).toBeDisabled();
    await composer.clear();
    await queue.click();
    await expect.poll(() => submitted.length).toBe(1);
    expect(submitted[0]).toMatchObject({ prompt: 'Attached keep-me.txt', multitask_strategy: 'enqueue',
      files: [{ name: 'keep-me.txt', data: expect.stringContaining('data:text/plain;base64,') }] });
    await expect(form.getByRole('button', { name: 'Remove file keep-me.txt', exact: true })).toHaveCount(0);
    await expect(view.getByRole('region', { name: 'Queued messages' })).toContainText('Attached keep-me.txt');
    await stop.click();
    await expect(view.getByRole('alert').filter({ hasText: 'Fixture Stop was rejected. Try again.' })).toBeVisible();
    await expect(stop).toBeEnabled();
    await stop.click();
    await expect(view.getByRole('alert').filter({ hasText: 'Fixture Stop was rejected' })).toHaveCount(0);
    await expect(view.getByText('No active run.', { exact: true })).toBeVisible();
    await stop.click();
    await expect(view.getByText(/Stop requested/)).toBeVisible();
    expect(stopped).toEqual(Array.from({ length: 3 }, () => ({ reason: 'Stopped by owner' })));
    if (route === 'ai-chat') {
      await composer.fill('Keep this draft across the Droid shortcut.');
      await capture('Embedded chat draft with Droid voice shortcut');
      await form.getByRole('button', { name: 'Open Droid voice' }).click();
      const shell = view.locator('.jg-ushell');
      await expect(shell).toHaveAttribute('data-destination', 'droid');
      await expect(view.locator('.jg-droid-panel')).toBeVisible();
      await shell.evaluate(() => history.back());
      await expect(shell).toHaveAttribute('data-destination', 'chat');
      await expect(composer).toHaveValue('Keep this draft across the Droid shortcut.');
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Embedded chat keeps confirmed model, stream and approval choices${surface} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.webui.predictions', 'off');
    });
    let reads = 0;
    let releaseCatalog!: () => void;
    const catalogGate = new Promise<void>(resolve => { releaseCatalog = resolve; });
    let active = 'fixture-a';
    let effort = 'medium';
    let mode = 'ask_on_write';
    let modelChangeAttempts = 0;
    let approvalChangeAttempts = 0;
    const models = [{ id: 'fixture-a' }, { id: 'fixture-b' }];
    const writes: unknown[] = [];
    await page.route(url => url.pathname.endsWith('/v1/models'), async request => {
      reads++;
      const snapshot = { models, active, routing: { reasoning_effort: effort } };
      if (reads === 1) await catalogGate;
      return request.fulfill({ json: snapshot });
    });
    await page.route(url => url.pathname.endsWith('/v1/models/routing'), request => {
      if (request.request().method() !== 'PUT') return request.fallback();
      const body = request.request().postDataJSON();
      writes.push(body);
      effort = body.reasoning_effort;
      return request.fulfill({ json: { ok: true, active, routing: { reasoning_effort: effort } } });
    });
    await page.route(url => url.pathname.endsWith('/v1/models/select'), request => {
      const body = request.request().postDataJSON();
      writes.push(body);
      if (body.model === 'fixture-b' && ++modelChangeAttempts === 1) {
        return request.fulfill({ json: { ok: true, active, routing: { primary: active, reasoning_effort: effort } } });
      }
      active = body.model;
      return request.fulfill({ json: { ok: true, active, routing: { reasoning_effort: effort } } });
    });
    await page.route(url => url.pathname === '/workspace-api/health', request =>
      request.fulfill({ json: { ok: true, profile: 'core', model: active, autonomy_mode: mode } }));
    await page.route(url => url.pathname.endsWith('/v1/execution-mode'), request => {
      const body = request.request().postDataJSON();
      writes.push(body);
      if (body.autonomy_mode === 'workspace_sandbox' && ++approvalChangeAttempts === 1) {
        return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture approval conflict.' } });
      }
      if (body.autonomy_mode === 'workspace_sandbox' && approvalChangeAttempts === 2) {
        return request.fulfill({ json: { ok: true, autonomy_mode: mode } });
      }
      mode = body.autonomy_mode;
      return request.fulfill({ json: { ok: true, autonomy_mode: mode } });
    });
    if (route === 'ai-chat') {
      await page.route(url => url.pathname.endsWith('/v1/cognition/briefing'), request =>
        request.fulfill({ json: { ok: true, pending_approvals_count: 0,
          recent_actions: [{ kind: 'fixture', summary: 'Synthetic briefing update' }] } }));
    }
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const view = nativeFeature(page);
    const composer = view.getByRole('textbox', { name: 'Message Jaeger' });
    const picker = view.locator('.jg-run-info');
    const pickerToggle = picker.locator(':scope > summary');
    const report = [];
    const frame = await composer.evaluate(() => location.pathname + location.search);
    const capture = async (state: string, control: import('@playwright/test').Locator) =>
      report.push({ route, frame, state, controls: await inventoryControls(control) });
    try {
      const stale = page.waitForResponse(response => response.url().endsWith('/v1/models'));
      await pickerToggle.click();
      await expect.poll(() => reads).toBe(1);
      const slider = picker.getByRole('slider', { name: 'Thinking effort' });
      await expect(slider).toHaveAttribute('aria-valuetext', 'medium');
      await capture('Embedded chat effort controls', picker);
      await slider.press('ArrowRight');
      await expect(slider).toHaveAttribute('aria-valuetext', 'high');
      releaseCatalog();
      await (await stale).finished();
      await slider.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
      await expect(slider).toHaveAttribute('aria-valuetext', 'high');
    } finally {
      releaseCatalog();
    }
    await pickerToggle.press('Escape');
    await pickerToggle.click();
    const model = picker.getByRole('button', { name: 'Choose chat model' });
    await expect(model).toContainText('fixture-a');
    await model.click();
    const list = picker.getByRole('group', { name: 'Available models' });
    await expect(list.getByRole('button', { name: 'fixture-b' })).toBeVisible();
    await capture('Embedded chat model options', picker);
    await list.getByRole('button', { name: 'fixture-a', exact: true }).click();
    await expect(model).toContainText('fixture-a');
    await model.click();
    await picker.getByRole('button', { name: /Thinking effort/ }).click();
    await model.click();
    await list.getByRole('button', { name: 'fixture-b' }).click();
    await expect(picker.getByRole('alert')).toContainText('The Gateway could not save this selection.');
    await expect(list.getByRole('button', { name: 'fixture-a', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await list.getByRole('button', { name: 'fixture-b' }).click();
    await expect(model).toContainText('fixture-b');
    await picker.getByText('Stream details', { exact: true }).click();
    const streaming = picker.getByRole('group', { name: 'Live stream details' });
    await capture('Embedded chat stream details controls', picker);
    for (const name of ['Live reasoning', 'Live tool details']) {
      const control = streaming.getByRole('checkbox', { name });
      const prior = await control.isChecked();
      await control.click();
      expect(await control.isChecked()).toBe(!prior);
    }
    await pickerToggle.press('Escape');
    await expect(pickerToggle).toBeFocused();
    const approval = view.getByRole('button', { name: 'Approval mode', exact: true });
    await approval.click();
    const menu = view.getByRole('menu', { name: 'How should Jaeger actions be approved?' });
    const approveForMe = menu.getByRole('menuitemradio', { name: /^Approve for me/ });
    const ask = menu.getByRole('menuitemradio', { name: /Ask for approval/ });
    await expect(menu.getByRole('menuitemradio', { name: /^Full access/ })).toBeDisabled();
    await capture('Embedded chat local approval options', menu);
    await expect(ask).toHaveAttribute('aria-checked', 'true');
    await ask.click();
    await expect(menu).toHaveCount(0);
    await approval.click();
    await approveForMe.click();
    await expect(menu.getByRole('alert')).toContainText('Fixture approval conflict.');
    await approveForMe.click();
    await expect(menu.getByRole('alert')).toContainText('The Gateway could not confirm this approval mode.');
    await expect(ask).toHaveAttribute('aria-checked', 'true');
    await approveForMe.click();
    await expect(approval).toContainText('Approve for me');
    expect(writes).toEqual([{ reasoning_effort: 'high' }, { model: 'fixture-a' }, { model: 'fixture-b' },
      { model: 'fixture-b' }, { autonomy_mode: 'ask_on_write' },
      ...Array.from({ length: 3 }, () => ({ autonomy_mode: 'workspace_sandbox' }))]);
    if (route === 'ai-chat') {
      const briefing = view.locator('.jg-return-briefing');
      await briefing.locator('summary').click();
      await expect(briefing.getByText(/Synthetic briefing update/)).toBeVisible();
      await capture('Embedded chat briefing action controls', briefing);
      await briefing.getByRole('button', { name: 'Dismiss', exact: true }).click();
      await expect(briefing).toHaveCount(0);
      await page.reload();
      await briefing.locator('summary').click();
      await briefing.getByRole('button', { name: 'Open Office', exact: true }).click();
      await expect(view.locator('.jg-ushell')).toHaveAttribute('data-destination', 'office');
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
