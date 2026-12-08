import { expect, test, type Frame, type Locator, type Page } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
import { sections } from '../src/navigation';
import { extendSections, productTitles } from '../src/product/registry';

const navigation = extendSections(sections(() => null));
const routes = [...new Set([...navigation.flatMap(section => section.items.map(item => item.id)), ...Object.keys(productTitles)])];
const selector = 'button, a[href], input:not([type=hidden]), textarea, select, summary, [contenteditable=true], [draggable=true], [role=button], [role=checkbox], [role=combobox], [role=link], [role=menuitem], [role=menuitemcheckbox], [role=menuitemradio], [role=option], [role=radio], [role=separator][tabindex], [role=slider], [role=spinbutton], [role=switch], [role=tab], [role=treeitem]';

async function controls(scope: Frame | Locator) {
  return scope.locator(selector).evaluateAll(nodes => nodes.flatMap(node => {
    const element = node as HTMLElement;
    if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible' || element.closest('[inert], [aria-hidden=true]')) return [];
    for (let closed = element.closest('details:not([open])'); closed; closed = closed.parentElement?.closest('details:not([open])') ?? null) {
      if (!closed.querySelector(':scope > summary')?.contains(element)) return [];
    }
    const namedBy = (element.getAttribute('aria-labelledby') ?? '').split(/\s+/).map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' ');
    const label = [element.getAttribute('aria-label'), namedBy, (element as HTMLInputElement).labels?.[0]?.textContent,
      element.innerText, element.textContent, element.title, element.getAttribute('placeholder')]
      .find(candidate => candidate?.trim()) ?? '';
    const rect = element.getBoundingClientRect();
    const inViewport = rect.width > 0 && rect.height > 0 && rect.top >= 0 && rect.bottom <= innerHeight && rect.left >= 0 && rect.right <= innerWidth;
    const disabled = element.matches(':disabled,[aria-disabled=true]');
    const hit = inViewport && !disabled ? document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2) : null;
    return [{
      tag: element.localName,
      role: element.getAttribute('role'),
      label: label.trim().replace(/\s+/g, ' ').slice(0, 160),
      testId: element.getAttribute('data-testid'),
      className: element.getAttribute('class'),
      type: element.getAttribute('type'),
      id: element.id || null,
      result: disabled ? 'disabled in this state' : 'discovered, action not exercised in this pass',
      disabled,
      inViewport,
      centerReceivesPointer: hit ? element.contains(hit) : null,
      naturallyFocusable: !disabled && element.tabIndex >= 0,
    }];
  }));
}

function openedWorkspace() {
  localStorage.setItem('jaeger.office.motion', 'off');
  localStorage.setItem('jaeger.onboarding.dismissed', '1');
}

async function waitForFeature(page: Page, id: string) {
  const feature = page.locator('.ai-feature iframe');
  if (!await feature.count()) return;
  await expect(page.locator('.ai-feature .ai-loading'), `${id} feature loads`).toHaveCount(0, { timeout: 20000 });
  const frame = feature.contentFrame();
  await expect(frame.locator('body'), `${id} iframe presents a page`).toBeVisible({ timeout: 5000 });
  if (id === 'ai-tools') {
    await expect(frame.getByRole('region', { name: /^Registered tools/ }).locator('summary').first()).toBeVisible();
  }
}

for (const width of [390, 565, 1440]) {
  test(`inventory rendered controls and exercise the section rail at ${width}px`, async ({ page, baseURL }, info) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(openedWorkspace);
    const origin = new URL(baseURL!).origin;
    // This discovery pass must never send credentials or requests to a third-party service.
    await page.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort());
    const errors: { route: string; message: string }[] = [];
    const report: object[] = [];
    let current = 'chat';
    page.on('pageerror', error => errors.push({ route: current, message: error.message }));
    try {
      await page.goto('/#chat', { waitUntil: 'domcontentloaded' });
      for (const section of navigation) {
        const toggle = page.getByRole('button', { name: `${section.title} section`, exact: true });
        await toggle.click({ timeout: 5000 });
        await expect.soft(toggle, `section rail opens ${section.title}`).toHaveAttribute('aria-expanded', 'true', { timeout: 1500 });
        const panel = page.getByLabel('Section pages').filter({ visible: true });
        report.push({ surface: 'rail', section: section.id, action: 'click', expanded: await toggle.getAttribute('aria-expanded'), controls: await controls(page.mainFrame()), panelVisible: await panel.isVisible() });
      }
      await page.keyboard.press('Escape');
      for (const id of routes) {
        current = id;
        const started = performance.now();
        await page.goto(`/?ui-audit=${encodeURIComponent(id)}#${id}`, { waitUntil: 'domcontentloaded', timeout: 15000 });
        await expect.soft(page.locator('[data-studio-route]'), id).toHaveAttribute('data-studio-route', id, { timeout: 4000 });
        await waitForFeature(page, id);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2);
        expect.soft(overflow, `${id} page overflows at ${width}px`).toBe(false);
        const frames = await Promise.all(page.frames().filter(frame => frame.url().startsWith(origin)).map(async frame => {
          const url = new URL(frame.url());
          const path = frame === page.mainFrame() ? url.pathname : url.pathname + url.search;
          const rendered = await controls(frame);
          expect.soft(rendered.filter(control => !control.label && control.naturallyFocusable).map(control => control.className),
            `${id}: focusable controls in ${path} have names`).toEqual([]);
          return { path, controls: rendered };
        }));
        report.push({ surface: 'route', id, overflow, inventoryMs: Math.round(performance.now() - started), frames });
      }
      expect.soft(errors, 'uncaught browser errors').toEqual([]);
    } finally {
      const path = info.outputPath('control-inventory.json');
      await writeFile(path, JSON.stringify({ width, routes, errors, report }, null, 2));
      await info.attach('control-inventory', { path, contentType: 'application/json' });
    }
  });
}

test('exercise search fields and native disclosures on every route', async ({ page, baseURL }, info) => {
  test.setTimeout(300_000);
  const origin = new URL(baseURL!).origin;
  const report: object[] = [];
  await page.addInitScript(openedWorkspace);
  await page.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort());
  try {
    for (const id of routes) {
      await page.goto(`/?ui-disclosures=${encodeURIComponent(id)}#${id}`, { waitUntil: 'domcontentloaded', timeout: 15000 });
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', id);
      await waitForFeature(page, id);
      for (const frame of page.frames().filter(frame => frame.url().startsWith(origin))) {
        const searches = await frame.getByRole('searchbox').all();
        for (const search of searches) {
          if (!await search.isVisible() || !await search.isEditable()) continue;
          const label = await search.getAttribute('aria-label') ?? await search.getAttribute('placeholder');
          const original = await search.inputValue();
          const probe = 'UI audit search';
          await search.fill(probe, { timeout: 25000 });
          await expect.soft(search, `${id}: ${label} accepts input`).toHaveValue(probe);
          await search.fill(original, { timeout: 25000 });
          await expect.soft(search, `${id}: ${label} restores its original value`).toHaveValue(original);
          report.push({ route: id, frame: frame.url().slice(origin.length), label, kind: 'search', restored: await search.inputValue() === original });
        }
        const disclosures = frame.locator('details > summary:first-of-type');
        const count = await disclosures.count();
        for (let index = 0; index < count; index++) {
          const summary = disclosures.nth(index);
          if (!await summary.isVisible()) continue;
          const label = (await summary.innerText()).trim().replace(/\s+/g, ' ');
          const details = summary.locator('..');
          const initial = await details.evaluate(element => (element as HTMLDetailsElement).open);
          // Enter activates the disclosure itself even when it contains other controls.
          const action = await summary.press('Enter', { timeout: 1500 }).then(() => null, error => String(error.message));
          const opened = await details.evaluate(element => (element as HTMLDetailsElement).open).catch(() => null);
          report.push({ route: id, frame: frame.url().slice(origin.length), label, kind: 'disclosure', initial, opened, action,
            controls: opened ? await controls(details) : [] });
          expect.soft(action, `${id}: ${label} can receive keyboard input`).toBeNull();
          expect.soft(opened, `${id}: ${label} toggles`).toBe(!initial);
          if (opened !== initial && (initial || await details.locator('details').count() === 0)) {
            await summary.press('Enter', { timeout: 1500 });
          }
        }
      }
    }
  } finally {
    const path = info.outputPath('interaction-inventory.json');
    await writeFile(path, JSON.stringify(report, null, 2));
    await info.attach('interaction-inventory', { path, contentType: 'application/json' });
  }
});

for (const width of [565, 1440]) {
  test(`every sidebar navigation row opens its own route at ${width}px`, async ({ page, baseURL }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: 900 });
    const origin = new URL(baseURL!).origin;
    await page.route(/^https?:\/\//, route => {
      const request = route.request();
      return new URL(request.url()).origin === origin && request.method() === 'GET' ? route.continue() : route.abort();
    });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
    });
    await page.goto('/#chat');
    const panel = page.getByLabel('Section pages').filter({ visible: true });
    for (const section of navigation) {
      const sectionButton = page.getByRole('button', { name: `${section.title} section`, exact: true });
      await sectionButton.click();
      await expect(sectionButton).toHaveAttribute('aria-expanded', 'true');
      for (const group of new Set(section.items.flatMap(item => item.group ? [item.group] : []))) {
        const caption = panel.getByRole('button', { name: group, exact: true });
        await caption.click();
        await expect(caption).toHaveAttribute('aria-expanded', 'false');
        await caption.click();
        await expect(caption).toHaveAttribute('aria-expanded', 'true');
      }
      for (const item of section.items.filter(item => !item.hidden && !item.disabled && !item.href)) {
        await test.step(`${section.title} → ${item.label}`, async () => {
          if (await sectionButton.getAttribute('aria-expanded') === 'false') await sectionButton.click();
          const row = panel.getByRole('button', { name: item.label, exact: true });
          await row.click({ timeout: 15000 });
          await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', item.id, { timeout: 10000 });
        });
      }
    }
  });
}
