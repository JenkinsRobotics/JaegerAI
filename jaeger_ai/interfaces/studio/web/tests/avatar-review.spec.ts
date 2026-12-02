import {test,expect} from '@playwright/test';
test('avatar reload stress captures renderer errors and checks framing and action contracts',async({page,request})=>{
 test.setTimeout(120000);
 await page.addInitScript(() => { try { localStorage.setItem('agent-avatar-visible', '1'); } catch { /* the renderer's own frame has no storage */ } });   // the avatar pane is closed by default
 const errors:string[]=[];page.on('pageerror',e=>errors.push(e.stack||e.message));
 const headers={'X-Jaeger-Request':'1'};
 const settings=(await(await request.get('/api/settings')).json()).avatar;
 for(let i=0;i<16;i++){
  await page.goto('about:blank');
  const response=await request.post('/api/avatar/settings',{headers,data:{...settings,enabled:true,pack:'jaeger',representation:'mascot_2d',width:512,height:512}});expect(response.ok()).toBe(true);
  await page.goto('/');
  await expect(page.locator('iframe[title="Avatar renderer"]')).toBeVisible();
  await page.getByLabel('Configure avatar',{exact:true}).click();
  await page.getByLabel('Avatar representation',{exact:true}).selectOption(i%2?'mascot_led':'mascot_3d');
  await page.getByRole('button',{name:'Apply avatar',exact:true}).click();
  await expect(page.getByRole('button',{name:'Apply avatar',exact:true})).toHaveCount(0);
  await page.reload();await expect(page.locator('iframe[title="Avatar renderer"]')).toBeVisible();
  if(errors.length) break;
 }
 console.log('AVATAR_PAGE_ERRORS',JSON.stringify(errors));
 const tools=await(await request.get('/api/avatar/tools')).json();
 for(const [kind,op] of [['emotions','emotion'],['reactions','reaction'],['actions','action']]){
  for(const value of tools.offers[kind]||[]){const r=await request.post('/api/avatar/act',{headers,data:{op,value}});expect(r.ok(),`${op}:${value}`).toBe(true);expect((await r.json()).ok,`${op}:${value}`).toBe(true);}
 }
 const view=await request.post('/api/avatar/view',{headers,data:{zoom:1.5}});expect(view.ok()).toBe(true);expect((await view.json()).zoom).toBe(1.5);
 await request.post('/api/avatar/settings',{headers,data:{...settings,enabled:true,representation:'mascot_2d',width:512,height:512}});
 expect(errors).toEqual([]);
});
