import { test } from 'node:test';
import assert from 'node:assert/strict';
import { moodFor } from './mood.ts';

test('the face shows the feeling, then what the agent is doing, and resets cleanly on done', () => {
  assert.equal(moodFor({ event: 'feeling', text: 'joy' }, 'neutral'), 'joy');
  assert.equal(moodFor({ event: 'state', text: 'thinking' }, 'joy'), 'thinking');
  assert.equal(moodFor({ event: 'state', text: 'Reviewing results (step 2)…' }, 'joy'), 'thinking');
  assert.equal(moodFor({ event: 'state', text: 'Using local · qwen3.5:9b' }, 'joy'), 'thinking');
  assert.equal(moodFor({ event: 'thinking', text: 'planning...' }, 'neutral'), 'thinking');
  assert.equal(moodFor({ event: 'tool', phase: 'running', text: 'shell' }, 'neutral'), 'thinking');
  assert.equal(moodFor({ event: 'state', text: 'hearing you' }, 'joy'), 'listening');
  assert.equal(moodFor({ event: 'state', text: 'speaking' }, 'joy'), 'joy');
  assert.equal(moodFor({ event: 'state', text: 'idle' }, 'joy'), 'neutral');
  assert.equal(moodFor({ event: 'done' }, 'thinking'), 'neutral');
  assert.equal(moodFor({ event: 'reset' }, 'thinking'), 'neutral');
  assert.equal(moodFor({ event: 'assistant', text: 'Hi' }, 'joy'), null);
});
