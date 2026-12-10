import {test,expect} from '@playwright/test';
import {SETTINGS_ITEMS} from '../src/settings/catalog';
const panel='.nx-dock .nx-panel-title';
test('every Settings sidebar control stays in Settings',async({page})=>{
 await page.goto('/#settings-home');
 for(const item of SETTINGS_ITEMS.filter(item=>item.group!=='Robot & Avatar')){
  await page.getByRole('button',{name:item.label,exact:true}).click();
  await expect(page).toHaveURL(new RegExp('#'+item.id+'$'));
  await expect(page.locator(panel)).toHaveText('Settings');
  await expect(page.getByRole('searchbox',{name:'Search settings navigation'})).toBeVisible();
 }
});
test('embodiment links open Robot and policy links stay in Settings',async({page})=>{
 await page.goto('/#embodiment');
 await page.getByRole('link',{name:'Open avatar packs →',exact:true}).click();
 await expect(page).toHaveURL(/#config-avatars$/);await expect(page.locator(panel)).toHaveText('Robot');
 await page.goto('/#permissions');await page.getByRole('link',{name:'Autonomy and limits →'}).click();
 await expect(page).toHaveURL(/#config-cadence$/);await expect(page.locator(panel)).toHaveText('Settings');
 await expect(page.getByRole('navigation',{name:'Agent space views'})).not.toBeVisible();
 await page.goto('/#capabilities');await page.getByRole('searchbox',{name:'Search capabilities'}).fill('Kanban');
 await page.getByRole('link',{name:'Open controls →'}).click();
 await expect(page).toHaveURL(/#config-board$/);await expect(page.locator(panel)).toHaveText('Settings');
 await page.getByRole('button',{name:'Work section',exact:true}).click();
 await expect(page.locator(panel)).toHaveText('Work');await expect(page).toHaveURL(/#board$/);
});

test('avatar preview opened from Settings stays there and releases its player',async({page,request})=>{
 const settings=await(await request.get('/api/settings')).json();
 await page.goto('/#config-avatars');
 await page.getByRole('searchbox',{name:'Filter packs'}).fill('Jaeger');
 await page.locator('.pack-card').first().click();
 await page.getByRole('button',{name:'Play',exact:true}).first().click();
 await expect(page).toHaveURL(/#config-demo$/);await expect(page.locator(panel)).toHaveText('Settings');
 const preview=page.locator('.demo-stage iframe');await expect(preview).toBeVisible();
 expect((await preview.boundingBox())!.height).toBeGreaterThan(160);
 expect((await(await request.get('/api/settings')).json()).avatar).toEqual(settings.avatar);
 await page.getByRole('button',{name:'General',exact:true}).click();
 await expect(page.locator(panel)).toHaveText('Settings');
 await expect.poll(async()=>(await(await request.get('/players')).json()).length).toBe(0);
});
