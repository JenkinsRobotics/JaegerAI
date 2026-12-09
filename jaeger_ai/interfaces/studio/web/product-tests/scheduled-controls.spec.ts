import { expect, test } from './audit-fixture';

for (const route of ['scheduled', 'config-scheduled']) for (const width of [390, 565, 1440]) {
  test(`scheduled task controls manage a one-time edit and recurring template on ${route} at ${width}px`, async ({ page }) => {
    const onceName = `Audit one-time task ${route} ${width}`;
    const reviewName = `Audit skill review ${route} ${width}`;
    await page.setViewportSize({ width, height: 724 });
    await page.goto(`/#${route}`);
    const form = page.locator('form').filter({ has: page.getByLabel('Task instructions') });
    const save = form.getByRole('button', { name: 'Save schedule' });
    const name = form.getByLabel('Name', { exact: true });
    const instructions = form.getByLabel('Task instructions');
    const date = form.getByLabel('Date and time · this computer');
    const mode = form.getByRole('combobox', { name: 'When' });

    await test.step('Create a one-time schedule', async () => {
      await page.getByRole('button', { name: 'New scheduled task' }).click();
      await expect(mode).toHaveValue('once');
      await name.fill(onceName);
      await instructions.fill('Synthetic task in the isolated UI audit.');
      await date.fill('2099-02-03T09:25:37');
      await save.click();
      await expect(form).toBeHidden();
    });

    const once = page.getByRole('article').filter({ has: page.getByRole('heading', { name: new RegExp(`^${onceName}`) }) });
    await test.step('Edit instructions without choosing the same date again', async () => {
      const getFireTime = async () => {
        const response = await page.request.get('/api/schedules');
        expect(response.ok()).toBe(true);
        const { schedules } = await response.json();
        return schedules.find((row: { name: string }) => row.name === onceName).next_run_at;
      };
      const originalFireTime = await getFireTime();
      await once.getByRole('button', { name: 'Edit', exact: true }).click();
      await expect(date).toHaveValue('2099-02-03T09:25:37');
      await expect(name).not.toBeEditable();
      await instructions.fill('Revised synthetic instructions.');
      await save.click();
      await expect(once).toContainText('Revised synthetic instructions.');
      expect(await getFireTime()).toBe(originalFireTime);
    });

    await test.step('Pause, resume and cancel the saved schedule', async () => {
      await once.getByRole('button', { name: 'Pause', exact: true }).click();
      await expect(once.getByRole('heading')).toContainText('paused');
      await once.getByRole('button', { name: 'Edit', exact: true }).click();
      await expect(form.getByRole('button', { name: 'Save and resume schedule' })).toBeVisible();
      await form.getByRole('button', { name: 'Cancel', exact: true }).click();
      await once.getByRole('button', { name: 'Resume', exact: true }).click();
      await expect(once.getByRole('heading')).toContainText('active');
      await once.getByRole('button', { name: 'Cancel schedule' }).click();
      await expect(once).toBeHidden();
      await page.getByRole('button', { name: 'Completed & cancelled' }).click();
      await expect(once.getByRole('heading')).toContainText('cancelled');
      await page.getByRole('button', { name: 'Upcoming', exact: true }).click();
      await expect(once).toBeHidden();
    });

    const review = page.getByRole('article').filter({ has: page.getByRole('heading', { name: new RegExp(`^${reviewName}`) }) });
    await test.step('Apply and amend the recurring template', async () => {
      await page.getByRole('button', { name: 'Skill review template' }).click();
      await expect(name).toHaveValue('Weekly skill review');
      await expect(mode).toHaveValue('cron');
      const cron = form.getByLabel('Cron expression');
      await expect(cron).toHaveValue('0 9 * * 1');
      await name.fill(reviewName);
      await cron.fill('30 8 * * 2');
      await save.click();
      await expect(form).toBeHidden();
      await page.getByRole('button', { name: 'All', exact: true }).click();
      await expect(review).toContainText('30 8 * * 2');
      await review.getByRole('button', { name: 'Edit', exact: true }).click();
      await mode.selectOption('once');
      await expect(date).toBeVisible();
      await form.getByRole('button', { name: 'Cancel', exact: true }).click();
      await expect(review).toContainText('30 8 * * 2');
      await review.getByRole('button', { name: 'Cancel schedule' }).click();
      await expect(review.getByRole('heading')).toContainText('cancelled');
    });

    await test.step('Toggle scheduler and open task results', async () => {
      const scheduler = page.getByRole('switch', { name: 'Run scheduled tasks' });
      await expect(scheduler).toBeEnabled();
      const wasEnabled = await scheduler.isChecked();
      await page.route('**/api/settings/patch', route => route.fulfill({ status: 409, json: { error: 'Audit conflict' } }), { times: 1 });
      await scheduler.click();
      await expect(page.getByRole('alert')).toContainText('Audit conflict');
      await expect(scheduler).toBeChecked({ checked: wasEnabled });
      await scheduler.click();
      await expect(page.getByRole('status').filter({ hasText: wasEnabled ? 'Scheduler paused' : 'Scheduler enabled' })).toBeVisible();
      await scheduler.click();
      await expect(page.getByRole('status').filter({ hasText: wasEnabled ? 'Scheduler enabled' : 'Scheduler paused' })).toBeVisible();
      await page.getByRole('link', { name: /Review task results/ }).click();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route',
        route === 'config-scheduled' ? 'config-tasks' : 'tasks');
    });
  });
}
