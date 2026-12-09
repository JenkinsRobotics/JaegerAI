import { expect, test as browserTest, type Frame, type Locator, type Page } from '@playwright/test';

export { expect };

export function nativeFeature(page: Page): Locator {
  return page.locator('.ai-feature.ai-feature-native > div').filter({ visible: true }).first();
}

export async function openSettings(page: Page, route: string, width: number, category: string) {
  await page.setViewportSize({ width, height: 900 });
  await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
  await page.goto(`/#${route}`);
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const feature = nativeFeature(page);
  const nav = feature.getByRole('navigation', { name: 'Settings categories' });
  const menu = nav.locator('.jg-category-toggle');
  await expect(nav).toBeVisible();
  if (await menu.isVisible() && await menu.getAttribute('aria-expanded') !== 'true') await menu.click();
  await nav.getByRole('button', { name: category, exact: true }).and(nav.locator(':not(.jg-category-toggle)')).click();
  const panel = feature.getByRole('region', { name: category, exact: true });
  await expect(panel).toBeVisible();
  return panel;
}

export async function openShellMenu(page: Page, label: string): Promise<Locator> {
  await page.locator('.nx-tray').waitFor({ state: 'visible' });
  const more = page.getByRole('button', { name: 'More sections', exact: true });
  if (await more.isVisible()) {
    await more.click();
    const sheet = page.getByRole('dialog', { name: 'All sections and controls', exact: true });
    await expect(sheet).toBeVisible();
    await sheet.getByRole('button', { name: label, exact: true }).click();
    return more;
  }
  const btn = page.getByRole('button', { name: label, exact: true }).first();
  await btn.click();
  return btn;
}

export async function selectAuditedOption(control: Locator, option: string) {
  await control.selectOption(option);
  await confirmAuditedSelection(control, option);
}

export async function confirmAuditedSelection(control: Locator, option: string) {
  await expect(control).toHaveValue(option);
  await control.evaluate(element => element.dispatchEvent(new Event('studio-audit:verified-selection', { bubbles: true })));
}

export const controlSelector = 'button, a[href], input:not([type=hidden]), textarea, select, summary, [contenteditable=true], [draggable=true], [role=button], [role=checkbox], [role=combobox], [role=group][tabindex], [role=link], [role=menuitem], [role=menuitemcheckbox], [role=menuitemradio], [role=option], [role=radio], [role=separator][tabindex], [role=slider], [role=spinbutton], [role=switch], [role=tab], [role=treeitem]';

export async function inventoryControls(scope: Frame | Locator, skipTrigger = false) {
  return scope.locator(controlSelector).evaluateAll((nodes, omitTrigger) => {
    const trigger = omitTrigger ? nodes.find(node => node.localName === 'summary') : undefined;
    return nodes.flatMap(node => {
      const element = node as HTMLElement;
      if (trigger?.contains(element)) return [];
      if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible' || element.closest('[inert], [aria-hidden=true]')) return [];
      for (let closed = element.closest('details:not([open])'); closed; closed = closed.parentElement?.closest('details:not([open])') ?? null) {
        if (!closed.querySelector(':scope > summary')?.contains(element)) return [];
      }
      const namedBy = (element.getAttribute('aria-labelledby') ?? '').split(/\s+/).map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' ');
      const wrappingLabel = (element as HTMLInputElement).labels?.[0]?.cloneNode(true) as HTMLElement | undefined;
      wrappingLabel?.querySelectorAll('input, select, textarea, button').forEach(child => child.remove());
      const historyTitle = element.matches('.history-row[draggable]') ? element.querySelector('.history-open[title]')?.getAttribute('title')
        : element.matches('.history-group .history-open[title]') ? element.title : null;
      const label = [element.getAttribute('aria-label'), namedBy, wrappingLabel?.textContent, historyTitle,
        element.matches('.workspace-file-name[title="outputs/workspace-audit-report.txt"]') ? element.title : '',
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
        panelSection: element.closest('.nx-dock, .nx-fly')?.querySelector('.nx-panel-title')?.textContent?.trim() ?? null,
        expanded: element.getAttribute('aria-expanded'),
        pressed: element.getAttribute('aria-pressed'),
        type: element.getAttribute('type'),
        id: element.id || null,
        result: disabled ? 'disabled in this state' : 'discovered, action not exercised in this pass',
        disabled,
        inViewport,
        centerReceivesPointer: hit ? element.contains(hit) : null,
        naturallyFocusable: !disabled && element.tabIndex >= 0,
      }];
    });
  }, skipTrigger);
}

type ObservedAction = {
  route: string;
  frame: string;
  width: number;
  tag: string;
  type: string | null;
  role: string | null;
  label: string;
  id: string | null;
  testId: string | null;
  action: string;
};

export const test = browserTest.extend<{ controlAudit: void }>({
  controlAudit: [async ({ context, baseURL }, use, info) => {
    const origin = new URL(baseURL!).origin;
    await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort());
    const actions = new Map<string, ObservedAction & { count: number }>();
    await context.exposeBinding('__studioAuditAction', (_, action: ObservedAction) => {
      const key = JSON.stringify(action);
      const existing = actions.get(key);
      if (existing) existing.count++;
      else actions.set(key, { ...action, count: 1 });
    });
    await context.addInitScript(({ origin, selector }) => {
      if (location.origin !== origin) return;
      const report = (window as Window & { __studioAuditAction: (action: ObservedAction) => Promise<void> }).__studioAuditAction;
      const keys = ['Enter', ' ', 'Escape', 'Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'];
      const observe = (event: Event) => {
        if ((!event.isTrusted && event.type !== 'studio-audit:verified-selection' && event.type !== 'studio-audit:verified-file-upload')
          || (event instanceof KeyboardEvent && !keys.includes(event.key))) return;
        const path = event.composedPath();
        const draggable = event.type === 'contextmenu'
          ? path.find((node): node is HTMLElement => node instanceof HTMLElement && node.draggable)
          : undefined;
        const control = draggable ?? path.find((node): node is HTMLElement => node instanceof HTMLElement && node.matches(selector));
        if (!control || !window.top) return;
        const wrappingLabel = (control as HTMLInputElement).labels?.[0]?.cloneNode(true) as HTMLElement | undefined;
        wrappingLabel?.querySelectorAll('input, select, textarea, button').forEach(child => child.remove());
        const labelIds = control.getAttribute('aria-labelledby')?.split(/\s+/) ?? [];
        const labelled = labelIds.map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' ');
        const historyTitle = control.matches('.history-row[draggable]') ? control.querySelector('.history-open[title]')?.getAttribute('title')
          : control.matches('.history-group .history-open[title]') ? control.title : null;
        const label = [
          control.getAttribute('aria-label'), labelled, wrappingLabel?.textContent, historyTitle,
          control.matches('.workspace-file-name[title="outputs/workspace-audit-report.txt"]') ? control.title : '',
          control.localName === 'textarea' || control.isContentEditable ? '' : control.innerText,
          control.title, control.getAttribute('placeholder'),
        ].find(value => value?.trim()) ?? '';
        const top = window.top;
        const view = new URLSearchParams(location.search).get('view');
        void report({
          route: top.document.querySelector('[data-studio-route]')?.getAttribute('data-studio-route') ?? top.location.hash.slice(1),
          width: top.innerWidth,
          frame: location.pathname + (view ? `?view=${encodeURIComponent(view)}` : ''),
          tag: control.localName,
          type: control.getAttribute('type'),
          role: control.getAttribute('role'),
          label: label.trim().replace(/\s+/g, ' ').slice(0, 160),
          id: control.id || null,
          testId: control.getAttribute('data-testid'),
          action: event instanceof KeyboardEvent ? `key:${event.code || event.key}` : event.type,
        }).catch(() => {});
      };
      for (const name of ['click', 'contextmenu', 'input', 'change', 'keydown', 'dragend', 'studio-audit:verified-selection', 'studio-audit:verified-file-upload']) {
        document.addEventListener(name, observe, { capture: true, passive: true });
      }
    }, { origin, selector: controlSelector });
    try {
      await use();
    } finally {
      await info.attach('observed-control-actions', {
        body: JSON.stringify({ test: info.title, status: info.status, actions: [...actions.values()] }),
        contentType: 'application/json',
      });
    }
  }, { auto: true }],
});
