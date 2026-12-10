import { expect, test } from './audit-fixture';
import { sections } from '../src/navigation';

const agentPages = [
  ['ai-office', '.lo-topbar', '.lo-widget'],
  ['ai-assignments', '.work-hero', '.work-kpi'],
  ['subagents', '.space-heading', '.work-metrics > div'],
  ['ai-roster', '[data-testid="jaeger-virtual-office"] > .jg-card', '[data-testid="jaeger-virtual-office"] .jg-card'],
  ['ai-agents', '.jg-mh-header', '.jg-mh-panel'],
  ['routines', '.jg-team-head', '.jg-team-card'],
  ['ai-logs', '.work-hero', '.work-card'],
  ['efficiency', '.space-heading', '.oee-scores article'],
] as const;

const workPages = [
  ['board', '.space-heading', '.kanban-column'],
  ['tasks', '.space-heading', '.space-request'],
  ['goals', '.space-heading', '.workspace > .workspace-actions'],
  ['ai-work', '.jg-page-hero', '.jg-glass-card'],
  ['ai-goals', '.jg-page-hero', '.jg-glass-card'],
  ['proposals', '.space-heading', '.work-now'],
  ['scheduled', '.settings-page > header', '.settings-section'],
  ['cadence', '.space-heading', '.settings-section'],
  ['workspace', '.space-heading', '.workspace > .workspace-actions'],
  ['pages', 'header.jg-team-head', '.jg-team-list'],
  ['ai-research', '.jg-workspace-page > form', '.jg-workspace-page > form'],
] as const;

const robotPages = [
  ['droid', '.droid-page-heading', '.droid-page .droid-card'],
  ['ai-droid', '.jg-droid-header', '.jg-droid-panel .jg-card'],
  ['ai-live', '.workspace-topbar', '.live-stage-log'],
  ['device', '.device-heading', '.system-section'],
  ['outputs', '.library-bar', '.library-bar'],
  ['system', '.tool-page > header', '.tool-page .panel'],
  ['embodiment', '.settings-page > header', '.settings-section'],
  ['voice', '.settings-page > header', '.settings-page .card'],
  ['audio-settings', '.settings-page > header', '.settings-fields'],
  ['avatar-settings', '.settings-page > header', '.settings-fields'],
  ['config-avatars', '.library-bar', '.pack-card'],
  ['config-device', '.device-heading', '.system-section'],
  ['stream-deck', '.settings-page > header', '.settings-section'],
  ['config-outputs', '.library-bar', '.library-bar'],
  ['display-settings', '.robot-ui .settings > header', '.robot-ui .settings > section'],
] as const;

const studioPages = [
  ['ai-studio', '.jg-studio-head', '.jg-timeline-tracks'],
  ['ai-creator', '.jg-page-hero', '.jg-glass-card'],
  ['ai-feed', '.jg-page-hero', '.jg-glass-card'],
  ['ai-youtube', '.jg-page-hero', '.jg-glass-card'],
  ['ai-media', '.jg-page-hero', '.jg-glass-card'],
  ['avatars', '.library-bar', '.pack-card'],
  ['character', '.character-heading', '.character-workspace > header'],
  ['demo', '.demo-bar', '.demo-side'],
  ['assets', '.tool-page > header', '.tool-page .panel'],
  ['perform', '.stage-page > header', '.stage-script'],
  ['scenes', '.asset-editor > header', '.asset-editor .panel'],
  ['sequences', '.asset-editor > header', '.asset-editor .panel'],
  ['bitmaps', '.asset-editor > header', '.asset-editor .panel'],
] as const;

const sidebar = sections(() => null);
const settingsPages = sidebar.find(section => section.id === 'settings')!.items
  .filter(item => !item.hidden)
  .map(item => [
    item.id,
    '.settings-page > header, .jg-page-hero, .jg-mh-header, .work-hero, .space-heading, .tools-heading, .connections-heading, .jg-tools-heading, .jg-browser-intro, .jg-settings-detail > h2',
    '.settings-section, .settings-fields, .settings-page .card, .jg-glass-card, .jg-mh-panel, .work-kpi, .work-now, .tools-policy, .jg-tools-controls, .jg-browser-card, .jg-settings-detail .jg-card, .connections-browser .library-bar, .jg-stat-tile',
  ] as const);

for (const [section, pages] of [['Agents', agentPages], ['Work', workPages], ['Robot', robotPages], ['Studio', studioPages], ['Settings', settingsPages]] as const) for (const width of [390, 1440]) {
  test(`${section} pages share the Persistent goals surfaces at ${width}px`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.office.motion', 'off');
    });
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('/#ai-goals');
    const reference = page.locator('.ai-feature .jg-page-hero');
    await expect(reference).toBeVisible();
    const referenceStyle = await reference.evaluate(el => {
      const hero = getComputedStyle(el);
      const canvas = getComputedStyle(el.closest('.ai-feature')!);
      return { canvas: canvas.backgroundColor, surface: hero.backgroundImage, radius: hero.borderRadius };
    });

    for (const [route, header, card] of pages) {
      await test.step(route, async () => {
        await page.evaluate(route => { location.hash = route; }, route);
        const surface = page.locator('[data-studio-route="' + route + '"] > .page-body');
        const hero = surface.locator(header).filter({ visible: true }).first();
        const heroReady = await hero.waitFor({ state: 'visible', timeout: 3000 }).then(() => true, () => false);
        expect.soft(heroReady, `${route} renders its header`).toBe(true);
        if (heroReady) {
          await expect.soft(hero).toHaveCSS('background-image', referenceStyle.surface, { timeout: 1000 });
          await expect.soft(hero).toHaveCSS('border-radius', referenceStyle.radius, { timeout: 1000 });
        }
        await expect(surface).toHaveCSS('background-color', referenceStyle.canvas);
        await expect.soft(surface.locator(card).filter({ visible: true }).first(), `${route} renders its styled card`).toHaveCSS('background-image', referenceStyle.surface, { timeout: 3000 });
        await expect(surface.locator('.studio-error-boundary:visible')).toHaveCount(0);
        if (route === 'ai-office') {
          for (const label of ['Zoom out', 'Zoom in', 'Reset zoom']) {
            const icon = surface.getByRole('button', { name: label, exact: true }).locator('svg');
            await expect(icon).toBeVisible();
          }
        }
        const horizontalOverflow = await surface.evaluate(el => el.scrollWidth - el.clientWidth);
        expect.soft(horizontalOverflow, `${route} fits the page width`).toBeLessThanOrEqual(2);
      });
    }
  });
}

for (const width of [390, 1440]) {
  test(`Chat shares the Persistent goals palette at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('agent-avatar-visible', '0');
    });
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('/#ai-goals');
    const goals = page.locator('.ai-feature .jg-page-hero').filter({ visible: true });
    await expect(goals).toBeVisible();
    const reference = await goals.evaluate(element => ({
      canvas: getComputedStyle(element.closest('.ai-feature')!).backgroundColor,
      panel: getComputedStyle(element).backgroundImage,
      radius: getComputedStyle(element).borderRadius,
    }));
    await page.evaluate(() => { location.hash = 'chat'; });
    const chat = page.locator('[data-studio-route="chat"] > .page-body');
    const composer = chat.locator('.composer');
    await expect(chat.getByRole('combobox', { name: 'Message the agent' })).toBeEditable();
    await expect(chat).toHaveCSS('background-color', reference.canvas);
    await expect(composer).toHaveCSS('background-image', reference.panel);
    await expect(composer).toHaveCSS('border-radius', reference.radius);
    await expect(chat.locator('.chat-tabs')).toHaveCSS('background-image', reference.panel);
    await expect(chat.getByRole('log', { name: 'Conversation' })).toHaveCSS('background-image', 'none');
    await expect(chat.locator('.studio-error-boundary')).toHaveCount(0);

    await page.evaluate(() => { location.hash = 'rooms'; });
    const rooms = page.getByRole('region', { name: 'Group rooms' });
    await expect(rooms.locator('.jg-team-head')).toHaveCSS('background-image', reference.panel);
    await expect(rooms.locator('.jg-team-list')).toHaveCSS('background-image', reference.panel);
  });
}
