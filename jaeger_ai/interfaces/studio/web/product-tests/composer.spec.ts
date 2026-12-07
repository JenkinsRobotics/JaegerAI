import { expect, test } from '@playwright/test';
import type { Conversation } from '../src/types';

test('long chat history keeps the composer in a narrow viewport', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 724 });
  await page.route('**/api/conversation', async route => {
    const response = await route.fetch();
    const conversation: Conversation = await response.json();
    conversation.history = Array.from({ length: 30 }, (_, index) => ({
      id: index + 1,
      user: `Saved message ${index + 1}`,
      answer: 'A saved reply in the conversation history.',
      outcome: 'completed',
    }));
    await route.fulfill({ response, json: conversation });
  });
  await page.goto('/#chat');

  const history = page.getByRole('log', { name: 'Conversation' });
  const rail = page.getByRole('slider', { name: 'Smart checkpoints' });
  await rail.press('Home');
  await rail.press('Enter');
  await expect(history.locator('.exchange')).toHaveCount(30);
  await expect(history.getByText('Saved message 1', { exact: true })).toBeInViewport();
  await expect(page.getByRole('combobox', { name: 'Message the agent' })).toBeInViewport({ ratio: 1 });
  await expect.poll(() => history.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true);
});
