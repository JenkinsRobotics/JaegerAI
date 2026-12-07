import { expect, test } from '@playwright/test';

test('scheduled task controls manage a one-time edit and the recurring template', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 724 });
  await page.goto('/#scheduled');
  const form = page.locator('form').filter({ has: page.getByLabel('Task instructions') });
  const save = form.getByRole('button', { name: 'Save schedule' });
  const name = form.getByLabel('Name', { exact: true });
  const instructions = form.getByLabel('Task instructions');
  const date = form.getByLabel('Date and time · this computer');
  const mode = form.getByRole('combobox', { name: 'When' });

  await test.step('Create a one-time schedule', async () => {
    await page.getByRole('button', { name: 'New scheduled task' }).click();
    await expect(mode).toHaveValue('once');
    await name.fill('Audit one-time task');
    await instructions.fill('Synthetic task in the isolated UI audit.');
    await date.fill('2099-02-03T09:25');
    await save.click();
    await expect(form).toBeHidden();
  });

  const once = page.getByRole('article').filter({ has: page.getByRole('heading', { name: /^Audit one-time task/ }) });
  await test.step('Edit instructions without choosing the same date again', async () => {
    await once.getByRole('button', { name: 'Edit', exact: true }).click();
    expect(await date.inputValue()).toMatch(/^2099-02-03T09:25(?::00)?$/);
    await expect(name).not.toBeEditable();
    await instructions.fill('Revised synthetic instructions.');
    await save.click();
    await expect(once).toContainText('Revised synthetic instructions.');
  });

  await test.step('Pause, resume and cancel the saved schedule', async () => {
    await once.getByRole('button', { name: 'Pause', exact: true }).click();
    await expect(once.getByRole('heading')).toContainText('paused');
    await once.getByRole('button', { name: 'Resume', exact: true }).click();
    await expect(once.getByRole('heading')).toContainText('active');
    await once.getByRole('button', { name: 'Cancel schedule' }).click();
    await expect(once).toBeHidden();
    await page.getByRole('button', { name: 'Completed & cancelled' }).click();
    await expect(once.getByRole('heading')).toContainText('cancelled');
  });

  const review = page.getByRole('article').filter({ has: page.getByRole('heading', { name: /^Audit skill review/ }) });
  await test.step('Apply and amend the recurring template', async () => {
    await page.getByRole('button', { name: 'Skill review template' }).click();
    await expect(name).toHaveValue('Weekly skill review');
    await expect(mode).toHaveValue('cron');
    const cron = form.getByLabel('Cron expression');
    await expect(cron).toHaveValue('0 9 * * 1');
    await name.fill('Audit skill review');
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
    const wasEnabled = await scheduler.isChecked();
    await scheduler.setChecked(!wasEnabled);
    await expect(page.getByRole('status').filter({ hasText: wasEnabled ? 'Scheduler paused' : 'Scheduler enabled' })).toBeVisible();
    await scheduler.setChecked(wasEnabled);
    await expect(page.getByRole('status').filter({ hasText: wasEnabled ? 'Scheduler enabled' : 'Scheduler paused' })).toBeVisible();
    await page.getByRole('link', { name: /Review task results/ }).click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'tasks');
  });
});
