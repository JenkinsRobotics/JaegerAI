import { test, expect } from '@playwright/test';

test('chat shows tool status and files, queues multiple messages and offers editing and steering', async ({page}) => {
  const activity = [
    {request_id:'active',event:'user',text:'Prepare the show'},
    {request_id:'active',event:'tool',text:'write_file',data:{call_id:'file',phase:'result',ok:true,files:[{path:'outline.md',kind:'created',diff:'--- outline.md\n+++ outline.md\n@@ -0,0 +1 @@\n+Scene one',added:1,removed:0}]}},
    {request_id:'active',event:'tool',text:'run_shell',data:{call_id:'shell',phase:'start',arguments:{command:'check-outline'}}},
  ];
  const queued: {id:string;text:string;delivery:string}[] = [];
  let seq=0;
  const state=(original:object)=>({...original,status:'working',ready:false,current_request:'active',queued:queued.length+1,chat_queue:queued});
  await page.route('**/api/state',async route=>{const r=await route.fetch();await route.fulfill({response:r,json:state(await r.json())});});
  await page.route('**/api/conversation',async route=>{const r=await route.fetch(),body=await r.json();await route.fulfill({response:r,json:{...body,state:state(body.state),activity,history:[]}});});
  await page.route('**/api/chat',async route=>{const body=route.request().postDataJSON();queued.push({id:String(++seq),text:body.text,delivery:'queued'});await route.fulfill({json:{ok:true}});});
  await page.route('**/api/chat/queue',async route=>{const body=route.request().postDataJSON(),i=queued.findIndex(m=>m.id===body.id);
    if(body.action==='edit')queued[i].text=body.text;
    if(body.action==='steer')queued[i].delivery='steering';
    if(body.action==='remove')queued.splice(i,1);
    await route.fulfill({json:{ok:true}});
  });
  await page.goto('/#chat');
  await expect(page.getByRole('status').filter({hasText:'Running command'})).toBeVisible();
  await expect(page.getByText('1 file changed')).toBeVisible();
  for(const text of ['Use blue lights','Add a greeting','Skip this message']){
    await page.getByLabel('Message the agent').fill(text);
    await page.getByRole('button',{name:'Queue message',exact:true}).click();
    await expect(page.getByLabel('Message the agent')).toHaveValue('');
  }
  const queue=page.getByRole('region',{name:'Queued messages'});
  await expect(queue).toContainText('Up next · 3');
  const first=queue.locator('.chat-queue-row').first();
  await first.getByRole('button',{name:'Edit',exact:true}).click();
  await first.getByLabel('Edit queued message').fill('Use cyan lights');
  await first.getByRole('button',{name:'Save',exact:true}).click();
  await expect(first).toContainText('Use cyan lights');
  await first.getByRole('button',{name:'↳ Steer',exact:true}).click();
  await expect(first).toContainText('Steering at the next model step');
  await queue.locator('.chat-queue-row').last().getByRole('button',{name:'Remove',exact:true}).click();
  await expect(queue).toContainText('Up next · 2');
  await page.getByRole('button',{name:'View changes',exact:true}).click();
  await expect(page.getByLabel('Agent activity')).toContainText('1 file');
  await page.screenshot({path:'/tmp/jaeger-chat-work.png'});
  await page.setViewportSize({width:390,height:900});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('dictation preserves text typed while transcription finishes', async ({page}) => {
  await page.route('**/api/settings', async route => {
    const response=await route.fetch(),settings=await response.json();
    settings.voice={...settings.voice,enabled:false,microphone_enabled:false};
    await route.fulfill({response,json:settings});
  });
  await page.route('**/api/dictate/start',route=>route.fulfill({json:{ok:true}}));
  let release!: () => void;
  const held=new Promise<void>(resolve=>{release=resolve;});
  await page.route('**/api/dictate/stop',async route=>{await held;await route.fulfill({json:{text:'spoken words'}});});
  await page.goto('/#chat');
  const draft=page.getByLabel('Message the agent');
  await draft.fill('First draft');
  await page.getByRole('button',{name:'Dictate',exact:true}).click();
  await page.getByRole('button',{name:'Stop and write what I said',exact:true}).click();
  await draft.fill('Revised while waiting');
  release();
  await expect(draft).toHaveValue('Revised while waiting spoken words');
});
