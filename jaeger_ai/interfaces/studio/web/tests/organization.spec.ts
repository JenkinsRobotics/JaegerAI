import {test,expect} from '@playwright/test';
const headers={'X-Jaeger-Request':'1'};
test('agent work, scripted performances and embodiment are separate sections',async({page})=>{
 await page.goto('/');
 await expect(page.locator('nav[aria-label="Sections"] .nx-cat')).toHaveText(['Chat','Work','Agents','Studio','Robot']);
 await page.getByRole('button',{name:'Studio section',exact:true}).click();
 await page.locator('.nx-dock').getByRole('button',{name:'Stage & cues',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Stage & cues',exact:true})).toBeVisible();
 await expect(page.locator('.nx-dock').getByRole('button',{name:'Scenes & interactions',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Settings section',exact:true}).click();
 await page.getByRole('searchbox',{name:'Search settings navigation'}).fill('GPU');
 await page.locator('.nx-dock').getByRole('button',{name:'Agent runtime',exact:true}).click();
 await expect(page.getByLabel('GPU layers',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Sampling temperature',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Prune stale tool results',{exact:true})).toBeVisible();
});
test('preferences persist and apply across reload without restarting the runtime',async({page,request})=>{
 await page.goto('/#preferences');
 await page.getByLabel('Theme',{exact:true}).selectOption('light');
 await page.getByRole('button',{name:'Save & apply',exact:true}).click();
 await expect(page.getByText('Preferences saved.',{exact:true})).toBeVisible();
 await expect(page.locator('html')).toHaveAttribute('data-theme','light');
 await page.reload();await expect(page.getByLabel('Theme',{exact:true})).toHaveValue('light');
 await page.screenshot({path:'/tmp/jaeger-settings-light.png'});
 await page.getByLabel('Theme',{exact:true}).selectOption('dark');
 await page.getByRole('button',{name:'Save & apply',exact:true}).click();
 await expect(page.locator('html')).toHaveAttribute('data-theme','dark');
 expect((await(await request.get('/api/settings')).json()).app.theme).toBe('dark');
});
test('scheduled work can be created, paused and cancelled through the real store',async({page,request})=>{
 await page.goto('/#scheduled');await page.getByRole('button',{name:'New scheduled task',exact:true}).click();
 const name='Review schedule '+Date.now();await page.getByLabel('Name',{exact:true}).fill(name);
 await page.getByLabel('Task instructions').fill('Create a note in the workspace.');
 await page.getByLabel('When',{exact:true}).selectOption('cron');await page.getByLabel('Cron expression',{exact:true}).fill('0 9 * * *');
 await page.getByRole('button',{name:'Save schedule',exact:true}).click();
 const row=page.locator('.scheduled-task').filter({hasText:name});await expect(row).toBeVisible();await row.getByRole('button',{name:'Pause',exact:true}).click();await expect(row.getByRole('button',{name:'Resume',exact:true})).toBeVisible();
 await row.getByRole('button',{name:'Cancel schedule',exact:true}).click();
 await page.getByRole('button',{name:'Completed & cancelled',exact:true}).click();await expect(row).toContainText('cancelled');
 expect((await(await request.get('/api/schedules')).json()).enabled).toBe(false);
});
test('scripted stage validates and saves actual scenes without model work',async({page,request})=>{
 await page.goto('/#perform');
 const canvas=page.frameLocator('iframe[title="Avatar renderer"]').locator('#out');
 await expect.poll(()=>canvas.evaluate((c:HTMLCanvasElement)=>c.getContext('2d')!.getImageData(0,0,c.width,c.height).data.some((n,i)=>i%4!==3&&n>100))).toBe(true);
 await page.screenshot({path:'/tmp/jaeger-stage-loaded.png'});
 await page.getByLabel('Scene steps',{exact:true}).fill('emotion: joy\nsay: Welcome, everyone!\nlisten: Your line\nsay: Thank you.');
 await page.getByRole('button',{name:'Validate cues',exact:true}).click();await expect(page.locator('.cue-sheet')).toContainText('Welcome, everyone!');await expect(page.locator('.cue-sheet')).toContainText('Human cue');
 await page.getByLabel('Scene name',{exact:true}).fill('review_stage');await page.getByRole('button',{name:'Save scene',exact:true}).click();await expect(page.getByText('Scene saved.',{exact:true})).toBeVisible();
 const saved=await(await request.get('/texts/file?path=scenes/review_stage.scene')).json();expect(saved.text).toContain('Welcome, everyone!');
 await page.getByRole('button',{name:'Scene library',exact:true}).click();await expect(page.locator('.robot-ui').getByRole('heading',{name:'Scenes & interactions',exact:true})).toBeVisible();
 await page.locator('.list button').filter({hasText:'review_stage.scene'}).click();await expect(page.getByRole('button',{name:'Open on stage',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Open on stage',exact:true}).click();await expect(page.getByLabel('Scene steps',{exact:true})).toHaveValue(saved.text);
});
test('settings data export and credentials never expose stored secrets',async({page,request})=>{
 await page.goto('/#credentials');await page.getByLabel('Environment variable',{exact:true}).fill('UI_REVIEW_TOKEN');await page.getByLabel('Secret',{exact:true}).fill('review-private-value');await page.getByRole('button',{name:'Store credential',exact:true}).click();await expect(page.getByLabel('Secret',{exact:true})).toHaveValue('');
 expect(await(await request.get('/api/settings/export')).text()).not.toContain('review-private-value');
 page.on('dialog',d=>d.accept());await page.getByRole('button',{name:'Remove',exact:true}).click();await expect(page.getByText('No credentials stored.',{exact:false})).toBeVisible();
 await page.goto('/#data-settings');const download=page.waitForEvent('download');await page.getByRole('button',{name:'Export settings',exact:true}).click();expect((await download).suggestedFilename()).toBe('jaeger-agent-settings.json');
});
