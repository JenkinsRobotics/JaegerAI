import assert from 'node:assert/strict';
import test from 'node:test';
import { captionCues } from './captions.ts';

test('captions balance a final word and allocate time in proportion to the spoken text', () => {
  const text = 'Count seconds between flash and boom to gauge the distance.';
  const cues = captionCues(text, line => line.length <= 52);
  assert.equal(cues.map(c => c.text).join(' '), text);
  assert.equal(cues.length, 2);
  assert.ok(cues[1].text.split(' ').length >= 3);
  assert.equal(cues[1].until, 1);
  assert.ok(cues[0].until > .35 && cues[0].until < .65);
});
