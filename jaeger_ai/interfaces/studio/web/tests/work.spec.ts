import {test,expect} from '@playwright/test';
const headers={'X-Jaeger-Request':'1'};
test('Kanban plans work, persists edits, filters Today and changes layout',async({page,request})=>{
 const beforeTasks=await(await request.get('/api/tasks')).json();
 await page.goto('/#board');
 await page.getByRole('button',{name:'New card',exact:true}).click();
 const title='Board review '+Date.now();
 await page.getByLabel('Card title',{exact:true}).fill(title);
 await page.getByLabel('Instructions',{exact:true}).fill('Review workspace/outline.md');
 await page.getByRole('combobox',{name:'Priority',exact:true}).selectOption('high');
 await page.getByLabel('Due date',{exact:true}).fill('2020-01-01');
 await page.getByRole('button',{name:'Save card',exact:true}).click();
 const selected=page.getByRole('region',{name:'Selected card'});
 await expect(selected.getByRole('heading',{name:title,exact:true})).toBeVisible();
 await selected.getByLabel('Move card to').selectOption('ready');
 await expect(page.getByRole('region',{name:'Next column'})).toContainText(title);
 const state=await(await request.get('/api/state')).json();
 if(['ready','working'].includes(state.status))await expect(selected.getByRole('button',{name:'Assign task',exact:true})).toBeEnabled();
 else await expect(selected.getByRole('button',{name:'Assign task',exact:true})).toBeDisabled();
 expect(await(await request.get('/api/tasks')).json()).toEqual(beforeTasks);
 await page.getByRole('group',{name:'Filter board'}).getByRole('button',{name:'Today',exact:true}).click();
 await expect(page.locator('.board-tile').filter({hasText:title})).toBeVisible();
 await page.getByRole('button',{name:'List',exact:true}).click();
 await page.reload();await expect(page.getByRole('button',{name:'List',exact:true})).toHaveAttribute('aria-pressed','true');
 await page.getByRole('searchbox',{name:'Search board'}).fill(title);
 await page.locator('.board-tile').filter({hasText:title}).click();
 await selected.getByRole('button',{name:'Edit card',exact:true}).click();
 await page.getByLabel('Progress notes',{exact:true}).fill('Keep the evidence in the workspace.');
 await page.getByRole('button',{name:'Save card',exact:true}).click();
 await expect(selected).toContainText('Keep the evidence in the workspace.');
 await page.getByRole('button',{name:'Kanban',exact:true}).click();
 await page.screenshot({path:'/tmp/jaeger-work-kanban.png'});
});
test('project sources and Deep Think approval are real persisted records',async({page,request})=>{
 const beforeTasks=await(await request.get('/api/tasks')).json();
 await page.goto('/#board');await page.getByRole('button',{name:'Project work',exact:true}).click();
 const title='Episode sources '+Date.now();
 await page.getByLabel('Project name',{exact:true}).fill(title);await page.getByLabel('Sources',{exact:true}).fill('workspace/outline.md\nhttps://example.com');await page.getByLabel('Desired outcome',{exact:true}).fill('Compare the sources for our episode.');await page.getByRole('button',{name:'Save project work',exact:true}).click();
 await expect(page.getByRole('region',{name:'Selected card'})).toContainText('workspace/outline.md');
 await page.locator('.nx-dock').getByRole('button',{name:'Proposals',exact:true}).click();
 const idea='Improve research skill '+Date.now();await page.getByLabel('New proposal').fill(idea);await page.getByRole('button',{name:'Add proposal',exact:true}).click();
 const row=page.locator('.proposal-card').filter({hasText:idea});await expect(row).toContainText('Awaiting approval');await row.getByRole('button',{name:'Approve proposal',exact:true}).click();await expect(row.getByRole('button',{name:'Run Deep Think',exact:true})).toBeVisible();
 expect(await(await request.get('/api/tasks')).json()).toEqual(beforeTasks);
 await row.getByRole('button',{name:'Reject proposal',exact:true}).click();
 await page.getByLabel('Filter proposals').selectOption('all');await expect(row).toContainText('Rejected');
});
test('sub-agents show an honest zero state and route to delegation controls',async({page})=>{
 await page.goto('/#subagents');await expect(page.getByRole('heading',{name:'No sub-agents are working',exact:true})).toBeVisible();
 await expect(page.getByLabel('Sub-agent counts')).toContainText('Active sub-agents');
 await page.getByLabel('Filter sub-agents').selectOption('all');await expect(page.getByRole('heading',{name:'No matching sub-agent assignments',exact:true})).toBeVisible();
 await page.getByRole('link',{name:'Sub-agent settings',exact:true}).click();await expect(page.getByRole('heading',{name:'Helpers',exact:true})).toBeVisible();
});
test('goal cadence settings and per-goal enrollment persist with independent opt-in',async({page,request})=>{
 const goal=await(await request.post('/api/workspace/goals',{headers,data:{title:'Cadence UI review',status:'active'}})).json();
 await page.goto('/#cadence');await page.getByLabel('Goal cooldown (minutes)').fill('10');await page.getByLabel('Maximum steps per hour').fill('2');await page.getByLabel('Steps before goal review').fill('2');await page.getByRole('button',{name:'Save cadence limits',exact:true}).click();
 await page.getByRole('button',{name:'Enable cadence',exact:true}).click();await expect(page.getByRole('button',{name:'Pause cadence',exact:true})).toBeVisible();
 await page.reload();await expect(page.getByLabel('Maximum steps per hour')).toHaveValue('2');await expect(page.getByRole('button',{name:'Pause cadence',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Pause cadence',exact:true}).click();await expect(page.getByRole('button',{name:'Enable cadence',exact:true})).toBeVisible();
 const row=page.locator('.cadence-goal').filter({hasText:'Cadence UI review'});await row.getByRole('button',{name:'Allow automatic steps',exact:true}).click();
 await page.reload();await expect(row.getByRole('button',{name:'Stop automatic steps',exact:true})).toBeVisible();
 const stored=(await(await request.get('/api/work/board')).json()).cadence;expect(stored.config.enabled).toBe(false);expect(stored.goals[goal.id].enabled).toBe(1);expect(stored.actions).toHaveLength(0);
});
test('capability map exposes backend access and unfinished integrations',async({page})=>{
 await page.goto('/#capabilities');await page.getByRole('searchbox',{name:'Search capabilities'}).fill('Deep Think');await expect(page.getByText(/Staged plans, execution, receipt checks/)).toBeVisible();
 await page.getByRole('link',{name:'Open controls →',exact:true}).click();await expect(page.getByRole('heading',{name:'Deep Think proposals',exact:true})).toBeVisible();
});
for(const width of [1440,1100,700])test(`work views fit the macOS shell at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height:980});const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
 for(const [view,title] of [['board','Work board'],['subagents','Sub-agents'],['cadence','Autonomy'],['proposals','Proposals'],['capabilities','Capability map']]){
  await page.goto('/#'+view);await expect(page.getByRole('heading',{name:title,level:2,exact:true})).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  const outside=await page.locator('.nx-main button,.nx-main input,.nx-main select').evaluateAll(elements=>elements.filter(el=>{const r=el.getBoundingClientRect();return r.width>0&&r.height>0&&r.y>=0&&r.y<innerHeight&&(r.left<0||r.right>innerWidth+1);}).map(el=>el.textContent));
  expect(outside,view).toEqual([]);
  if(view==='board')await page.screenshot({path:`/tmp/jaeger-work-${width}.png`});
 }
 expect(errors).toEqual([]);
});
