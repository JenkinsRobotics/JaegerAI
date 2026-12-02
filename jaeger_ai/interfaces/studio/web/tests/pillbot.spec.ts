import { test, expect } from '@playwright/test';

test('bundled Pill-Bot switches live in chat without replacing Jaeger defaults', async ({page, request}) => {
  const settings = await (await request.get('/api/settings')).json();
  expect(settings.avatar.pack).toBe('jaeger');
  const headers = {'X-Jaeger-Request':'1'};
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => localStorage.setItem('agent-avatar-visible','1'));
  try {
    const change = await request.post('/api/avatar/settings', {headers, data:{...settings.avatar, pack:'pill_bot',representation:'obsidian',accent:'#5b8fff'}});
    expect(change.ok()).toBe(true);
    const snapshot = await change.json();
    expect(snapshot.catalog.find((p: {id:string}) => p.id === 'pill_bot').representations).toEqual(['obsidian','pearl','ceramic','screen']);
    await page.goto('/');
    const canvas = page.getByRole('region',{name:'Avatar view'}).frameLocator('iframe[title="Avatar renderer"]').locator('#out');
    await expect.poll(() => canvas.evaluate((c: HTMLCanvasElement) => c.getContext('2d')!.getImageData(0,0,c.width,c.height).data.some((n,i) => i%4 !== 3 && n>100))).toBe(true);
    await page.getByLabel('Configure avatar',{exact:true}).click();
    await page.getByLabel('Avatar representation',{exact:true}).selectOption('screen');
    await page.getByLabel('Avatar output resolution',{exact:true}).selectOption('64x64');
    await page.getByRole('button',{name:'Apply avatar',exact:true}).click();
    await expect.poll(() => canvas.evaluate((c: HTMLCanvasElement) => [c.width,c.height])).toEqual([64,64]);
    await page.reload();
    await page.getByLabel('Configure avatar',{exact:true}).click();
    await expect(page.getByLabel('Avatar representation',{exact:true})).toHaveValue('screen');
    expect(errors).toEqual([]);
  } finally {
    await request.post('/api/avatar/settings',{headers,data:settings.avatar});
  }
});
