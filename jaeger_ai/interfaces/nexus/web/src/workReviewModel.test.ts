import assert from 'node:assert/strict';
import { test } from 'node:test';
import { combineWork, matchesView, summarizeFocus } from './workReviewModel.ts';

test('pyramid counts only explicitly recorded focus in the chosen period', () => {
  const now = 100 * 86400;
  const entries = [
    {area: 'Work', need: 'mastery', minutes: 75, recorded_at: now - 4 * 86400},
    {area: 'Learning', need: 'growth', minutes: 25, recorded_at: now - 12 * 86400},
  ];
  assert.equal(summarizeFocus(entries, 7, now).tiers.get('growth'), 0);
  const month = summarizeFocus(entries, 30, now);
  assert.equal(month.total, 100);
  assert.deepEqual(month.areas, [['Work', 75], ['Learning', 25]]);
});

test('review metadata overlays the original and does not duplicate it', () => {
  const source = {kind: 'reminder' as const, source_id: 'one', title: 'Source', due: '2027-01-01'};
  const [inbox] = combineWork([source], []);
  const result = combineWork([{...source, title: 'Renamed in Reminders'}], [
    {...inbox, state: 'waiting', next_action: 'Call back', need: 'connection'},
  ]);
  const [item] = result;
  assert.equal(result.length, 1);
  assert.equal(item.title, 'Renamed in Reminders');
  assert.equal(item.next_action, 'Call back');
  assert(matchesView(item, 'waiting', '2027-01-02'));
  assert(matchesView(item, 'today', '2027-01-02'));
});
