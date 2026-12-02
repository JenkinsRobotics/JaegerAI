import { test, expect, type Page } from "@playwright/test";

// A page is reached through its section: the rail's button for the section, then the page in the section's panel.
const SECTION: Record<string, string> = {
  "Tasks": "Agent space", "Avatar library": "Avatar", "Motion sequences": "Animatronics", Outputs: "Robot", Assets: "Avatar", "Stage & cues": "Animatronics",
  Workspace: "Agent space", Models: "Settings", Memory: "Settings", Tools: "Customize", Skills: "Customize", "Plugins & integrations": "Customize", "This robot": "Robot", System: "Robot",
  Identity: "Settings", Instructions: "Settings", Helpers: "Settings", "App icon": "Settings", "Menu bar": "Settings", Display: "Settings", Voice: "Settings",
};
async function open(page: Page, name: string) {
  if (name === "Conversation") return page.getByRole("button", { name: "Chat section", exact: true }).click();
  await page.getByRole("button", { name: `${SECTION[name]} section`, exact: true }).click();
  await page.locator(".nx-dock, .nx-fly").getByRole("button", { name, exact: true }).click();
}

test("chat model and voice controls stay in the conversation on desktop and mobile", async ({ page, request }) => {
  await page.goto("/");
  await page.getByRole("button", {name:"Choose chat model",exact:true}).click();
  await expect(page.getByRole("dialog", {name:"Chat model"})).toBeVisible();
  await page.getByText("Model configuration",{exact:true}).click();
  await expect(page.getByLabel("Reply tokens", {exact:true})).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", {name:"Chat voice controls",exact:true}).click();
  await expect(page.getByLabel("Speak replies", {exact:true})).toBeVisible();
  await expect(page.getByRole("heading", {name:"Conversation",exact:true})).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  await page.screenshot({path:"/tmp/jaeger-agent-chat-macos.png"});
  await page.setViewportSize({width:390,height:844});
  const dialog=page.getByRole("dialog", {name:"Chat voice"});
  await expect(dialog).toBeVisible();
  const box=await dialog.boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x+box!.width).toBeLessThanOrEqual(390);
  // No engine is running in the isolated test service. Muting needs no model.
  const response=await request.post('/api/chat/settings', {headers:{'X-Jaeger-Request':'1'},data:{voice:{speak_replies:false}}});
  expect(response.ok()).toBe(true);
  expect((await response.json()).restarted).toBe(false);
});

test("default Jaeger avatar renders and saves its view and accent", async ({ page }) => {
  await page.addInitScript(() => { try { localStorage.setItem('agent-avatar-visible', '1'); } catch { /* the renderer's own frame has no storage */ } });   // the avatar pane is closed by default
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Avatar view" });
  const canvas = panel.frameLocator('iframe[title="Avatar renderer"]').locator("#out");
  await expect.poll(async () => canvas.evaluate((c: HTMLCanvasElement) => {
    const pixels = c.getContext("2d")!.getImageData(0,0,c.width,c.height).data;
    return pixels.some((n, i) => i % 4 !== 3 && n > 100);
  })).toBe(true);
  await page.getByLabel("Configure avatar", { exact: true }).click();
  await expect(page.getByLabel("Avatar representation", { exact: true })).toHaveValue("mascot_2d");
  await page.getByLabel("Avatar representation", { exact: true }).selectOption("mascot_3d");
  await page.getByLabel("Avatar accent color", { exact: true }).fill("#ff589c");
  await page.getByRole("button", { name: "Apply avatar", exact: true }).click();
  await page.reload();
  await page.getByLabel("Configure avatar", { exact: true }).click();
  await expect(page.getByLabel("Avatar accent color", { exact: true })).toHaveValue("#ff589c");
  await page.getByLabel("Avatar representation", { exact: true }).selectOption("mascot_led");
  await page.getByLabel("Avatar output resolution", { exact: true }).selectOption("64x64");
  await page.getByRole("button", { name: "Apply avatar", exact: true }).click();
  await expect(async () => {
    expect(await canvas.evaluate((c: HTMLCanvasElement) => [c.width,c.height])).toEqual([64,64]);
  }).toPass({timeout:10000});
  expect(errors).toEqual([]);
});

test("operator pages use the real API and preserve edits", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Conversation", exact: true }),
  ).toBeVisible();
  await open(page, "Models");
  await expect(page.getByLabel("Provider", { exact: true })).toBeVisible();
  await page.getByLabel("Provider", { exact: true }).selectOption("openai");
  await page.getByLabel("Model ID", { exact: true }).fill("operator-ui-test");
  await page
    .getByLabel("Provider endpoint", { exact: true })
    .fill("http://127.0.0.1:9/v1");
  await page.getByRole("button", { name: "Save & apply", exact: true }).click();
  await expect(
    page.getByText(
      "Settings saved. The agent is starting with this configuration.",
    ),
  ).toBeVisible();
  await page.reload();
  await open(page, "Models");
  await expect(page.getByLabel("Model ID", { exact: true })).toHaveValue(
    "operator-ui-test",
  );
  await open(page, "Memory");
  await page.getByLabel("Key", { exact: true }).fill("preferred_name");
  await page.getByLabel("Value", { exact: true }).fill("Mochi");
  await page.getByRole("button", { name: "Save fact", exact: true }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Fact saved." }),
  ).toBeVisible();
  await expect(
    page.locator(".list-row").filter({ hasText: "preferred_name" }),
  ).toContainText("Mochi");
  await open(page, "Skills");
  await page.getByLabel("Skill name", { exact: true }).fill("operator-test");
  await page
    .getByLabel("Instructions (Markdown)", { exact: true })
    .fill(
      "---\nname: operator-test\ndescription: A local test skill.\n---\nRead the current time when asked.",
    );
  await page.getByRole("button", { name: "Save skill", exact: true }).click();
  await expect(
    page.locator(".list-row").filter({ hasText: "operator-test" }),
  ).toBeVisible();
  await open(page, "App icon");
  await page
    .getByRole("button", { name: "Jaeger shield", exact: true })
    .click();
  await open(page, "Menu bar");
  await page.getByLabel("Menu icon", { exact: true }).selectOption("pillbot");
  await page.getByLabel("Left-click menu", { exact: true }).selectOption("control_center");
  await page
    .getByRole("button", { name: "Save appearance", exact: true })
    .click();
  await expect(
    page.getByRole("status").filter({ hasText: "Appearance saved." }),
  ).toBeVisible();
  await page.reload();
  await open(page, "App icon");
  await expect(
    page.getByRole("button", { name: "Jaeger shield", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await open(page, "Menu bar");
  await expect(page.getByLabel("Menu icon", { exact: true })).toHaveValue(
    "pillbot",
  );
  await expect(
    page
      .frameLocator("iframe")
      .getByRole("button", { name: "Stop agent work", exact: true }),
  ).toBeVisible();
  for (const name of [
    "Tools",
    "Plugins & integrations",
    "Tasks",
    "Voice",
    "Identity",
    "Instructions",
    "Helpers",
    "This robot",
  ]) {
    await open(page, name);
    await expect(
      page.getByRole("heading", { name: name === "Plugins & integrations" ? "Integrations" : name, exact: true }),
    ).toBeVisible();
  }
  await page.getByRole("tab", { name: "Software & runtime", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Installed modules", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Monitor", exact: true }).click();
  await page.screenshot({
    path: "/tmp/jaeger-agent-device-desktop.png",
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("mobile navigation and forms remain usable", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await open(page, "Models");
  await expect(page.getByLabel("Provider", { exact: true })).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > innerWidth,
  );
  expect(overflow).toBe(false);
  await page.screenshot({
    path: "/tmp/jaeger-agent-models-mobile.png",
    fullPage: true,
  });
});

test("Rich TUI keeps its banner and commands and shares the primary session", async ({
  page,
  request,
}) => {
  await page.goto("/?surface=tui");
  await expect(page.getByText("Rich TUI", { exact: true })).toBeVisible();
  await expect(page.locator(".rich-banner")).toContainText("█████");
  await page
    .getByLabel("Rich TUI message", { exact: true })
    .fill("/help");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByLabel("Command result", {exact:true})).toContainText(
    "/new — Start a new conversation",
  );
  const state = await (await request.get("/api/state")).json();
  expect(state.session).toBe("robot");
  await page
    .getByLabel("Rich TUI message", { exact: true })
    .fill("/clear");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.locator(".rich-banner")).toBeVisible();
  await page.screenshot({
    path: "/tmp/jaeger-agent-rich-tui.png",
    fullPage: true,
  });
});

test('imported robot pages share the operator server and apply display settings', async ({ page, request }) => {
  await page.goto('/');
  await open(page, "Avatar library");
  await expect(page.getByRole('heading', {name:'Avatar library',exact:true})).toHaveCount(1);
  await page.getByLabel('Filter packs').fill('jaeger');
  await page.locator('.pack-card').first().click();
  await expect(page.locator('.pack-details').getByText('Version')).toBeVisible();
  await expect(page.getByRole('button', {name:'Play',exact:true}).first()).toBeVisible();
  await page.getByRole('button', {name:'View',exact:true}).click();
  await page.getByRole('menuitemradio', {name:'List view'}).click();
  await expect(page.locator('.pack-list tbody tr')).toHaveCount(1);
  await open(page, "Display");
  await page.getByLabel('Brightness', {exact:false}).fill('0.6');
  await page.getByLabel('Brightness', {exact:false}).press('Tab');
  await expect(page.getByRole('status').filter({hasText:'Applied'})).toBeVisible();
  expect((await (await request.get('/settings')).json()).settings.panel.brightness).toBe(.6);
  for (const name of ['Outputs', 'Assets', 'Motion sequences', 'Stage & cues', 'System']) {
    await open(page, name);
    await expect(page.locator('.robot-ui')).toBeVisible();
  }
});

test('tray Quick Ask opens the same conversation in a compact window', async ({page,request})=>{
  await page.goto('/?surface=menu');
  await expect(page.locator('input, textarea')).toHaveCount(0);
  await expect(page.getByRole('region',{name:'System usage'})).toContainText('RAM');
  const more=page.getByText('More controls',{exact:true});
  await more.click();
  await expect(more).toHaveCSS('outline-style','none');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Shift+Tab');
  await expect(more).toHaveCSS('outline-style','solid');
  await more.click();
  await page.screenshot({path:'/tmp/jaeger-agent-tray-macos.png'});
  const popupPromise=page.waitForEvent('popup');
  await page.getByRole('button',{name:'Ask Jaeger anything…'}).click();
  const popup=await popupPromise;
  await expect(popup.getByRole('combobox',{name:'Message the agent',exact:true})).toBeVisible();
  await expect(popup.locator('.app-sidebar')).toHaveCount(0);
  await popup.getByRole('button',{name:'Chat voice controls',exact:true}).click();
  await expect(popup.getByRole('dialog',{name:'Chat voice',exact:true})).toBeVisible();
  await expect(popup).toHaveURL(/surface=quick/);
  expect((await(await request.get('/api/state')).json()).session).toBe('robot');
  await popup.setViewportSize({width:390,height:680});
  expect(await popup.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  await popup.close();
});

test('chat window creates conversations, restores selection and fits narrow windows', async ({page, request, context}) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.setViewportSize({width:840,height:730});
  await page.goto('/?surface=quick');
  await expect(page.getByRole('navigation',{name:'Sections',exact:true})).toBeVisible();
  await expect(page.locator('.chat-title')).toHaveText('New chat');
  const original = (await (await request.get('/api/state')).json()).session;
  await page.getByLabel('Message the agent',{exact:true}).fill('Unsent draft in the original chat');
  await page.getByRole('button',{name:'New chat',exact:true}).click();
  await expect.poll(async () => (await (await request.get('/api/state')).json()).session).not.toBe(original);
  const fresh = (await (await request.get('/api/state')).json()).session;
  await expect(page.getByLabel('Message the agent',{exact:true})).toHaveValue('');
  await expect(page.getByRole('heading',{name:'What can I help with?'})).toBeVisible();
  await page.screenshot({path:'/tmp/jaeger-agent-chat-clean.png'});
  await page.getByRole('button',{name:'Chat section',exact:true}).click();
  const history = page.getByRole('complementary',{name:'Conversation history'});
  await expect(history).toBeVisible();
  const saved = history.getByRole('navigation',{name:'Saved conversations'});
  await expect(saved.locator('.history-open')).toHaveCount(2);
  await page.getByRole('searchbox',{name:'Search conversations'}).fill('no matching conversation');
  await expect(history.getByText('No matching chats')).toBeVisible();
  await page.getByRole('searchbox',{name:'Search conversations'}).fill('');
  await page.screenshot({path:'/tmp/jaeger-agent-chat-history.png'});
  await saved.locator('.history-open:not([aria-current])').click();
  await expect(page.getByLabel('Message the agent',{exact:true})).toHaveValue('Unsent draft in the original chat');
  expect((await (await request.get('/api/state')).json()).session).toBe(original);
  // Selection changes reach an already-open second window, without a new runtime.
  const other = await context.newPage();
  await other.goto('/?surface=quick');
  await request.post('/api/conversation/select',{headers:{'X-Jaeger-Request':'1'},data:{session:fresh}});
  await expect(page.getByLabel('Message the agent',{exact:true})).toHaveValue('');
  await other.reload();
  await other.getByRole('button',{name:'Chat section',exact:true}).click();
  await expect(other.locator('.conversation-history nav button[aria-current]')).toHaveCount(1);
  await other.close();
  await page.setViewportSize({width:390,height:680});
  await page.getByRole('button',{name:'Chat section',exact:true}).click();
  await expect(history).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(history).toBeHidden();
  await expect(page.getByRole('button',{name:'Chat section',exact:true})).toBeFocused();
  await page.getByRole('button',{name:'Chat voice controls',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'Chat voice',exact:true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/jaeger-agent-chat-narrow.png'});
  expect(errors).toEqual([]);
  await request.post('/api/conversation/select',{headers:{'X-Jaeger-Request':'1'},data:{session:original}});
});

test('the foot menus show the context window and the agent state, and switch avatar animation', async ({ page, request }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Context', exact: true }).click();
  const menu = page.locator('.nx-pop');
  await expect(menu.getByText(/Context window: \d+% left/)).toBeVisible();
  await expect(menu.getByRole('switch', { name: 'Compact automatically' })).toBeVisible();
  await expect(menu.getByText(/Helpers:/)).toBeVisible();
  await page.locator('.nx-menus button').last().click();
  await expect(menu.getByText('Status')).toBeVisible();
  await expect(menu.getByText('Model')).toBeVisible();
  await expect(menu.getByRole('switch', { name: 'Speak replies' })).toBeVisible();   // turning it on reloads the agent: not flipped here
  const control = menu.getByRole('switch', { name: 'Avatar animation' });
  const was = (await control.getAttribute('aria-checked')) === 'true';
  await control.click();
  await expect(control).toHaveAttribute('aria-checked', String(!was));
  expect((await (await request.get('/api/settings')).json()).avatar.enabled).toBe(!was);
  await control.click();
  await expect(control).toHaveAttribute('aria-checked', String(was));
});

test('the workspace lists the agent files beside the conversation and as a page', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
  await page.locator('.nx-pop').getByRole('button', { name: 'Workspace', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Workspace' }).getByLabel('Search the workspace')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Conversation' })).toBeVisible();
  await page.locator('.nx-pop').getByRole('button', { name: 'Workspace', exact: true }).click();   // the menu stays open: the same row closes the view
  await expect(page.getByRole('region', { name: 'Workspace' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await open(page, 'Workspace');
  await expect(page.getByRole('heading', { name: 'Files' })).toBeVisible();
});

test('a chat can be renamed, pinned, grouped and deleted from its row', async ({ page }) => {
  await page.goto('/');
  const list = page.getByRole('navigation', { name: 'Saved conversations' });
  const row = list.locator('.history-row').first();
  const menu = page.getByRole('menu');
  await row.hover(); await row.getByRole('button', { name: /^Options for/ }).click();
  await menu.getByRole('menuitem', { name: 'Rename' }).click();
  await page.getByLabel('Chat name').fill('Launch plan'); await page.getByLabel('Chat name').press('Enter');
  await expect(list.getByRole('button', { name: 'Launch plan', exact: false }).first()).toBeVisible();
  await row.hover(); await page.getByRole('button', { name: 'Options for Launch plan' }).click();
  await menu.getByLabel('New group').fill('Work'); await menu.getByLabel('New group').press('Enter');
  await expect(list.locator('.history-group', { hasText: 'Work' }).getByText('Launch plan')).toBeVisible();
  await page.getByRole('button', { name: 'Options for Launch plan' }).click();
  await menu.getByRole('menuitem', { name: 'Pin' }).click();
  await expect(list.locator('.history-group', { hasText: 'Pinned' }).getByText('Launch plan')).toBeVisible();
  await page.getByRole('button', { name: 'Options for Launch plan' }).click();
  await menu.getByRole('menuitem', { name: 'Delete permanently' }).click();
  await menu.getByRole('menuitem', { name: /Press again/ }).click();
  await expect(list.getByText('Launch plan')).toHaveCount(0);
});

test('the composer + adds a text file to the message and leads to tools', async ({ page }) => {
  await page.goto('/');
  const add = page.getByRole('dialog', { name: 'Add', exact: true });
  await expect(async () => {     // the page clears the draft once as the conversation loads: attach after that
    if (!(await add.count())) await page.getByRole('button', { name: 'Add to the message' }).click();
    await add.getByLabel('Text files to add').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('remember the milk') });
    await expect(page.getByLabel('Message the agent')).toHaveValue(/File notes\.txt:[\s\S]*remember the milk/, { timeout: 1000 });
  }).toPass({ timeout: 10000 });
  await page.getByRole('button', { name: 'Add to the message' }).click();
  await add.getByRole('button', { name: /^Tools/ }).click();
  await expect(page.getByRole('dialog', { name: 'Chat tools' })).toBeVisible();
});

test('agent access is chosen as chat only, read only or full access', async ({ page, request }) => {
  await page.goto('/');
  const access = page.getByRole('button', { name: /^Agent access:/ });
  await access.click();
  const menu = page.getByRole('dialog', { name: 'Chat permissions' });
  await menu.getByRole('button', { name: /^Read only/ }).click();
  await expect(access).toHaveText('Read only', { timeout: 15000 });
  const settings = (await (await request.get('/api/settings')).json()).agent;
  const tools: { name: string; side_effect: string; enabled: boolean }[] = await (await request.get('/api/tools')).json();
  expect(settings.tools_enabled).toBe(true);
  expect(settings.read_only_tools).toBe(true);
  expect(tools.every(t => t.side_effect === 'read' || !t.enabled)).toBe(true);
});
