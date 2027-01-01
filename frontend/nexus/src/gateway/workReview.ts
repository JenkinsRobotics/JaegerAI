import type { ReviewData } from '../workReviewModel.ts';
import { workRequest } from './work.ts';

type AppleReminder = { id: string; title: string; due?: string };
const review = '/v1/work/review';
const reminders = '/v1/work/apple-reminders';

export const loadReview = (signal: AbortSignal) => workRequest<ReviewData>(review, { signal });
export const saveReview = (body: object) => workRequest<ReviewData>(review, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});
export const reminderLists = () => workRequest<{lists: string[]}>(reminders);
export const readReminders = (name: string) =>
  workRequest<{reminders: AppleReminder[]}>(reminders + '?list=' + encodeURIComponent(name));
