import { expect, inventoryControls, test } from './audit-fixture';

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  test(`spelling corrections and dictionary retries preserve the draft on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    const suggestions: Record<string, string[]> = {
      writng: ['writing', 'written'], langauge: ['language'], SceneFixture: ['scene'], ProjectFixture: ['project'],
    };
    await page.route('**/api/spellcheck', request => {
      const { text } = request.request().postDataJSON() as { text: string };
      const issues = [...text.matchAll(/\b(writng|langauge|SceneFixture|ProjectFixture)\b/g)].map(match => {
        const word = match[0];
        return {
          word, start: match.index, end: match.index + word.length, tip: 'Fixture spelling tip',
          suggestions: suggestions[word], segments: [{ kind: 'fix', text: suggestions[word][0] }],
        };
      });
      return request.fulfill({ json: { issues } });
    });
    const requests: unknown[] = [];
    let releaseFirst!: () => void;
    const firstOutcome = new Promise<void>(resolve => { releaseFirst = resolve; });
    await page.route('**/api/spellcheck/learn', async request => {
      requests.push(request.request().postDataJSON());
      if (requests.length === 1) {
        await firstOutcome;
        return request.fulfill({ json: { learned: false } });
      }
      return request.fulfill({ json: { learned: true } });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-chat-session]')).toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
    const composer = page.locator('.composer');
    const editor = composer.getByRole('combobox', { name: 'Message the agent' });
    const spell = composer.getByRole('region', { name: 'Spelling Coach' });
    const add = (word: string) => spell.getByRole('button', { name: `Add ${word} to dictionary`, exact: true });
    const ignore = (word: string) => spell.getByRole('button', { name: `Ignore ${word}`, exact: true });
    const primary = (word: string) => spell.locator('.spell-pill-main').filter({ has: page.locator('del').filter({ hasText: word }) });
    const draft = '🧭 writng writng langauge SceneFixture ProjectFixture';
    await editor.fill(draft);
    const secondWriting = primary('writng').nth(1);
    await secondWriting.click();
    await expect(editor).toHaveValue('🧭 writng writing langauge SceneFixture ProjectFixture');
    await expect(spell).toContainText('4 tips');
    const report = [{ route, frame: '/', state: 'page: Spelling dictionary actions', controls: await inventoryControls(spell) }];
    try {
      await add('writng').click();
      await expect(add('writng')).toBeDisabled();
      await expect.poll(() => requests).toEqual([{ word: 'writng' }]);
    } finally {
      releaseFirst();
    }
    await expect(spell.getByRole('status')).toContainText('Could not add "writng"');
    await expect(add('writng')).toBeEnabled();
    await ignore('writng').click();
    await expect(add('writng')).toHaveCount(0);
    await ignore('langauge').click();
    await expect(add('langauge')).toHaveCount(0);
    await ignore('ProjectFixture').click();
    await expect(add('ProjectFixture')).toHaveCount(0);
    await add('SceneFixture').click();
    await expect(spell.getByRole('status')).toContainText('Added "SceneFixture"');
    await expect(editor).toHaveValue('🧭 writng writing langauge SceneFixture ProjectFixture');

    await page.reload();
    await expect(page.locator('[data-chat-session]')).toHaveAttribute('data-chat-session', /.+/);
    await editor.fill(draft);
    await expect(editor).toHaveValue(draft);
    await spell.getByRole('button', { name: /langauge.*language/ }).click();
    await expect(editor).toHaveValue('🧭 writng writng language SceneFixture ProjectFixture');
    await editor.fill(draft);
    await add('langauge').click();
    await expect(spell.getByRole('status')).toContainText('Added "langauge"');
    await expect(add('langauge')).toHaveCount(0);
    await spell.getByRole('button', { name: /SceneFixture.*scene/ }).click();
    await expect(editor).toHaveValue('🧭 writng writng langauge scene ProjectFixture');
    await spell.getByRole('button', { name: /ProjectFixture.*project/ }).click();
    await expect(editor).toHaveValue('🧭 writng writng langauge scene project');
    await add('writng').first().click();
    await expect(spell.getByRole('status')).toContainText('Added "writng"');
    await expect(add('writng')).toHaveCount(0);
    expect(requests).toEqual([{ word: 'writng' }, { word: 'SceneFixture' }, { word: 'langauge' }, { word: 'writng' }]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`dictation, spelling and clipboard controls work on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      Object.defineProperty(navigator, 'clipboard', { value: { readText: async () => 'fixture clipboard' } });
    });
    const settings = await (await page.request.get('/api/settings')).json();
    const state = await (await page.request.get('/api/state')).json();
    settings.voice = { ...settings.voice, enabled: false, microphone_enabled: false, speak_replies: false };
    await page.route('**/api/settings', request => request.fulfill({ json: settings }));
    const voiceSettings: unknown[] = [];
    await page.route('**/api/chat/settings', request => {
      const { voice } = request.request().postDataJSON();
      voiceSettings.push(voice);
      settings.voice = { ...settings.voice, ...voice };
      return request.fulfill({ json: { settings, state: { ...state, status: 'ready' }, restarted: false } });
    });
    const learned: unknown[] = [];
    await page.route('**/api/spellcheck/learn', request => {
      learned.push(request.request().postDataJSON());
      return request.fulfill({ json: { learned: true } });
    });
    await page.route('**/api/spellcheck', request => {
      const { text } = request.request().postDataJSON();
      const issues = [
        { word: 'writng', suggestions: ['writing', 'written'] },
        { word: 'langauge', suggestions: ['language'] },
        { word: 'SceneFixture', suggestions: ['scene'] },
        { word: 'ProjectFixture', suggestions: ['project'] },
      ].flatMap(({ word, suggestions }) => {
        const start = text.indexOf(word);
        return start < 0 ? [] : [{ word, start, end: start + word.length, tip: 'Fixture spelling tip', suggestions,
          segments: [{ kind: 'fix', text: suggestions[0] }] }];
      });
      return request.fulfill({ json: { issues } });
    });
    let transcript = 'simulated speech';
    let releaseStop: (() => void) | undefined;
    let stopGate: Promise<void> | undefined;
    let startAttempts = 0;
    const voiceCalls: string[] = [];
    await page.route(url => url.pathname.startsWith('/api/dictate/'), async request => {
      const action = new URL(request.request().url()).pathname.split('/').at(-1)!;
      voiceCalls.push(action);
      if (action === 'start' && ++startAttempts === 1) {
        return request.fulfill({ status: 409, json: { error: 'Fixture microphone unavailable' } });
      }
      if (action === 'stop') {
        await stopGate;
        return request.fulfill({ json: { text: transcript } });
      }
      return request.fulfill({ json: { recording: action === 'start' } });
    });

    await page.goto(`/#${route}`);
    const composer = page.locator('.composer');
    const editor = composer.getByRole('combobox', { name: 'Message the agent' });
    const button = (name: string) => composer.getByRole('button', { name, exact: true });
    const spell = composer.getByRole('region', { name: 'Spelling Coach' });
    const report: Array<{route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>>}> = [];
    const capture = async (state: string) => report.push({ route, frame: '/', state, controls: await inventoryControls(composer) });
    await expect(editor).toBeEditable();
    await editor.fill('writng langauge SceneFixture ProjectFixture');
    await expect(spell).toContainText('4 tips');
    await capture('page: Composer with spelling tips');
    await spell.getByRole('button', { name: 'written', exact: true }).click();
    await expect(editor).toHaveValue('written langauge SceneFixture ProjectFixture');
    await spell.getByRole('button', { name: 'Ignore SceneFixture' }).click();
    await spell.getByRole('button', { name: 'Add ProjectFixture to dictionary' }).click();
    expect(learned).toEqual([{ word: 'ProjectFixture' }]);
    await expect(spell.getByRole('status')).toContainText('Added "ProjectFixture" to your dictionary');
    await spell.getByRole('button', { name: 'Fix all', exact: true }).click();
    await expect(editor).toHaveValue('written language SceneFixture ProjectFixture');
    await expect(spell.getByRole('status')).toContainText('Fixed 1 spelling tip');

    await button('Spelling Coach on').click();
    await expect(button('Spelling Coach off')).toHaveAttribute('aria-pressed', 'false');
    await capture('page: Composer with Spelling Coach paused');
    await editor.fill('writng');
    await expect(spell).toBeHidden();
    await button('Spelling Coach off').click();
    await expect(spell.getByText('writng', { exact: true })).toBeVisible();
    await spell.getByRole('button', { name: /writng.*writing/ }).click();
    await expect(editor).toHaveValue('writing');

    await button('Preview clipboard').click();
    await expect(composer.getByRole('region', { name: 'Clipboard preview' })).toContainText('fixture clipboard');
    await capture('pane: Clipboard preview');
    await button('Close preview').click();
    await expect(composer.getByRole('region', { name: 'Clipboard preview' })).toBeHidden();
    await expect(editor).toHaveValue('writing');

    await button('Dictate').click();
    const microphoneError = page.getByRole('alert').filter({ hasText: 'Fixture microphone unavailable' });
    await expect(microphoneError).toBeVisible();
    await button('Dictate').click();
    const stop = button('Stop and write what I said');
    await expect(stop).toHaveAttribute('aria-pressed', 'true');
    await expect(button('Voice mode')).toBeDisabled();
    await capture('page: Composer dictation recording');
    stopGate = new Promise(resolve => { releaseStop = resolve; });
    try {
      await stop.click();
      await expect.poll(() => voiceCalls.at(-1)).toBe('stop');
      await expect(button('Dictate')).toBeDisabled();
      await editor.fill('draft typed while transcription was pending');
    } finally {
      releaseStop?.();
    }
    await expect(editor).toHaveValue('draft typed while transcription was pending simulated speech');
    await expect.soft(microphoneError).toBeHidden({ timeout: 1000 });

    transcript = 'This transcript does not fit.';
    const nearLimit = 'a'.repeat(15995);
    await editor.fill(nearLimit);
    await button('Dictate').click();
    await stop.click();
    await expect(button('Dictate')).toBeEnabled();
    await expect.soft(editor).toHaveValue(nearLimit, { timeout: 1000 });
    await expect(page.getByRole('alert').filter({ hasText: 'The transcription did not fit' })).toBeVisible();
    expect(voiceCalls).toEqual(['start', 'start', 'stop', 'start', 'stop']);
    await button('Voice mode').click();
    await expect(button('Leave voice mode')).toHaveAttribute('aria-pressed', 'true');
    await expect(button('Dictate')).toBeDisabled();
    await capture('page: Composer in voice mode');
    await button('Leave voice mode').click();
    await expect(button('Voice mode')).toHaveAttribute('aria-pressed', 'false');
    await expect(button('Dictate')).toBeEnabled();
    expect(voiceSettings).toEqual([
      { enabled: true, microphone_enabled: true, speak_replies: true },
      { microphone_enabled: false },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('Fix all corrects both occurrences after emoji through the local spell-check service', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#chat');
  const editor = page.getByRole('combobox', { name: 'Message the agent' });
  const draft = '🧭 `charicter 🧪` untill 🦾 untill';
  const checked = page.waitForResponse(response => response.url().endsWith('/api/spellcheck'));
  await editor.fill(draft);
  const response = await checked;
  expect(response.ok()).toBe(true);
  const result = await response.json();
  test.skip(result.engine === 'unavailable', 'Requires the macOS local spell-check service');
  expect(result.issues.map(({ word, start, end }: { word: string; start: number; end: number }) =>
    [word, draft.slice(start, end)])).toEqual([['untill', 'untill'], ['untill', 'untill']]);
  await page.getByRole('button', { name: 'Fix all', exact: true }).click();
  await expect(editor).toHaveValue('🧭 `charicter 🧪` until 🦾 until');
});
