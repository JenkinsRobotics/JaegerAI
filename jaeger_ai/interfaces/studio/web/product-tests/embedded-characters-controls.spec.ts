import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

const poses = [
  ['Raise Hands', { move: 'raise_hands', emotion: 'joy' }],
  ['Wave', { gesture: 'wave', emotion: 'joy' }],
  ['Celebrate', { move: 'celebrate', emotion: 'excited' }],
  ['Heart', { move: 'heart', emotion: 'love' }],
  ['Bow', { move: 'bow', emotion: 'neutral' }],
  ['Spin', { move: 'spin', emotion: 'excited' }],
  ['Dance', { move: 'dance', emotion: 'singing' }],
  ['Nod', { gesture: 'nod', emotion: 'joy' }],
] as const;

for (const width of [390, 565, 1440]) {
  test(`Embedded Characters opens each tab and exercises fixture identity, cards and gestures at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let offline = true;
    let identity = { ai_name: 'Fixture Companion', owner_name: 'Fixture Owner', voice_id: 'af_heart', personality: '', mission: '' };
    let active: string | null = null;
    const cards: Array<{ character_id: string; name: string }> = [];
    const identities: unknown[] = [];
    const cardWrites: unknown[] = [];
    const cardImports: unknown[] = [];
    const commands: unknown[] = [];
    await page.route(url => url.pathname.endsWith('/v1/identity'), request => {
      if (request.request().method() === 'PUT') {
        const values = request.request().postDataJSON();
        identities.push(values);
        identity = { ...identity, ...values };
      }
      return request.fulfill({ json: { ok: true, identity } });
    });
    await page.route(url => /\/v1\/characters(?:\/|$)/.test(url.pathname), request => {
      const path = new URL(request.request().url()).pathname.split('/v1/characters')[1];
      if (request.request().method() === 'GET' && !path) {
        if (offline) return request.abort('connectionrefused');
        return request.fulfill({ json: { ok: true, identity, characters: cards, office_team: [], active_character_id: active } });
      }
      if (request.request().method() === 'POST' && !path) {
        const values = request.request().postDataJSON();
        cardWrites.push(values);
        const card = { ...values, character_id: values.character_id || 'fixture-created' };
        cards.push(card);
        if (values.activate) active = card.character_id;
        return request.fulfill({ json: { ok: true, character: card, active_character_id: active } });
      }
      if (request.request().method() === 'POST' && path === '/default/activate') {
        active = null;
        return request.fulfill({ json: { ok: true, active_character_id: null } });
      }
      if (request.request().method() === 'POST' && path === '/import') {
        const values = request.request().postDataJSON();
        cardImports.push(values);
        const card = values.card_json
          ? { character_id: 'fixture-json', name: values.card_json.data.name }
          : { character_id: 'fixture-png', name: 'Fixture PNG' };
        cards.push(card);
        active = card.character_id;
        return request.fulfill({ json: { ok: true, character: card, active_character_id: active } });
      }
      return request.abort();
    });
    await page.route(url => url.pathname.endsWith('/v1/avatar/perform'), request => {
      commands.push(request.request().postDataJSON());
      return request.fulfill({ json: { ok: true } });
    });
    await page.goto('/#ai-agents');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const body = frame.locator('.jg-content').first();
    const status = (text: string | RegExp) => body.getByRole('status').filter({ hasText: text });
    await expect(status('Could not load characters & team')).toBeVisible();
    const framePath = await body.evaluate(() => location.pathname + location.search);
    const report = [];
    const snapshot = async (state: string) => report.push({
      route: 'ai-agents', frame: framePath, state, controls: await inventoryControls(body),
    });
    await snapshot('Characters initial load failed');
    await body.getByRole('button', { name: 'Dismiss', exact: true }).click();
    offline = false;
    await body.getByRole('button', { name: 'Refresh characters and team' }).click();
    const guide = body.getByRole('button', { name: 'How Layers Work' });
    const layer = body.getByText(/Your Companion \(Fixture Companion\)/);
    await expect(layer).toBeVisible();
    await guide.click();
    await expect(layer).toHaveCount(0);
    await guide.click();
    await expect(layer).toBeVisible();
    const edit = body.getByRole('button', { name: 'Edit', exact: true });
    await edit.click();
    const name = body.getByRole('textbox', { name: 'Companion / Droid Name' });
    await expect(name).toHaveValue('Fixture Companion');
    await snapshot('Characters companion editor open');
    await name.fill('Unsaved companion fixture');
    await body.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(name).toHaveCount(0);
    expect(identities).toEqual([]);
    await edit.click();
    await expect(name).toHaveValue('Fixture Companion');
    await name.fill('  Edited Companion  ');
    await selectAuditedOption(body.getByRole('combobox', { name: 'Default Voice' }), 'am_adam');
    await body.getByRole('textbox', { name: 'Personality & Communication Style' }).fill('Concise fixture');
    await body.getByRole('textbox', { name: 'Core Mission' }).fill('Keep test data local');
    await body.getByRole('button', { name: 'Save Companion' }).click();
    await expect(status('Updated your companion (Edited Companion)')).toBeVisible();
    expect(identities).toEqual([{ ai_name: 'Edited Companion', voice_id: 'am_adam', personality: 'Concise fixture', mission: 'Keep test data local' }]);
    await body.getByRole('button', { name: 'Browse Starters' }).click();
    await snapshot('Characters starter cards expanded');
    const starters = body.getByRole('button', { name: /^Add & Use / });
    const initialStarterLabels = await starters.evaluateAll(buttons => buttons.map(button => button.getAttribute('aria-label')!));
    expect(initialStarterLabels.length).toBeGreaterThan(1);
    expect(new Set(initialStarterLabels).size).toBe(initialStarterLabels.length);
    for (const [index, label] of initialStarterLabels.entries()) {
      const starter = body.getByRole('button', { name: label, exact: true });
      await starter.click();
      await expect(starter).toHaveCount(0);
      expect(cardWrites[index]).toMatchObject({ activate: true, character_id: expect.any(String), name: label.slice('Add & Use '.length) });
    }
    await body.getByRole('button', { name: 'Use Default' }).click();
    await expect(status('Using your default companion')).toBeVisible();
    await expect(starters).toHaveCount(0);
    for (const [label] of poses) {
      await body.getByRole('button', { name: label, exact: true }).click();
      await expect(status(`Sent pose: ${label}.`)).toBeVisible();
    }
    expect(commands).toEqual(poses.map(([, body]) => body));
    const tabs = body.getByRole('tablist');
    await tabs.getByRole('tab', { name: /Digital Office Team/ }).click();
    await expect(body.getByText('Build Your Digital Office Team')).toBeVisible();
    await body.getByRole('button', { name: 'Hire Team Member' }).click();
    await snapshot('Characters hire form open');
    await expect(body.getByRole('textbox', { name: 'Role / Job Title' })).toBeVisible();
    await body.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(body.getByRole('textbox', { name: 'Role / Job Title' })).toHaveCount(0);
    await tabs.getByRole('tab', { name: 'Create & Import' }).click();
    await expect(body.getByText('Create a Character', { exact: true })).toBeVisible();
    const create = body.getByRole('button', { name: 'Create & Activate' });
    await snapshot('Characters create and import tab');
    await expect(create).toBeDisabled();
    await body.getByRole('textbox', { name: 'Name', exact: true }).fill('Local Fixture Card');
    await body.getByRole('textbox', { name: 'Role / Tagline' }).fill('Fixture record');
    await body.getByRole('textbox', { name: 'Personality & Instructions' }).fill('Answer with a test marker');
    await body.getByRole('textbox', { name: 'Voice Tone / Style (Optional)' }).fill('Concise');
    await body.getByRole('textbox', { name: /Mannerisms/ }).fill('Wave; Nod');
    await body.getByRole('textbox', { name: 'Backstory / Lore (Optional)' }).fill('A disposable test character');
    await selectAuditedOption(body.getByRole('combobox', { name: 'Mode' }), 'roleplay');
    await selectAuditedOption(body.getByRole('combobox', { name: 'Voice', exact: true }), 'am_adam');
    const memorySharing = body.getByRole('checkbox', { name: /^Share my personal memory with this character/ });
    await memorySharing.press('Space');
    await expect(memorySharing).not.toBeChecked();
    await create.click();
    await expect(status('Created and activated Local Fixture Card')).toBeVisible();
    await expect(tabs.getByRole('tab', { name: 'Characters', exact: true })).toHaveAttribute('aria-selected', 'true');
    expect(cardWrites.at(-1)).toMatchObject({
      name: 'Local Fixture Card', mode: 'roleplay', role: 'Fixture record', personality: 'Answer with a test marker',
      style: 'Concise', mannerisms: ['Wave', 'Nod'], backstory: 'A disposable test character', voice_id: 'am_adam',
      share_owner_memory: false, activate: true,
    });
    const importTab = tabs.getByRole('tab', { name: 'Create & Import', exact: true });
    const chooseCard = body.getByRole('button', { name: 'Choose PNG / JSON Card', exact: true });
    const chooseFixture = async (name: string, mimeType: string, buffer: Buffer) => {
      const [picker] = await Promise.all([page.waitForEvent('filechooser'), chooseCard.click()]);
      await picker.setFiles({ name, mimeType, buffer });
    };
    await importTab.click();
    await chooseFixture('malformed.json', 'application/json', Buffer.from('{ invalid'));
    await expect(status(/JSON/)).toBeVisible();
    expect(cardImports).toEqual([]);
    const jsonCard = { spec: 'chara_card_v2', spec_version: '2.0', data: { name: 'Fixture JSON', description: 'Disposable persona' } };
    await chooseFixture('fixture.json', 'application/json', Buffer.from(JSON.stringify(jsonCard)));
    await expect(status('Imported Fixture JSON')).toBeVisible();
    await expect(tabs.getByRole('tab', { name: 'Characters', exact: true })).toHaveAttribute('aria-selected', 'true');
    const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';
    await importTab.click();
    await chooseFixture('fixture.png', 'image/png', Buffer.from(png, 'base64'));
    await expect(status('Imported Fixture PNG')).toBeVisible();
    expect(cardImports).toEqual([
      { card_json: jsonCard, activate: true },
      { png_base64: `data:image/png;base64,${png}`, activate: true },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
