import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanSpeechText, createSentenceStreamer, extractReadySentences } from './voiceConversation.ts';

test('cleanSpeechText strips markdown syntax and voice tags cleanly', () => {
  const cleaned = cleanSpeechText('### Status\n**All 5 hosts** are `live`! [check](https://example.com) [laugh]\n```py\nprint(1)\n```');
  assert.ok(!cleaned.includes('**'));
  assert.ok(!cleaned.includes('`'));
  assert.ok(!cleaned.includes('[laugh]'));
  assert.ok(cleaned.includes('All 5 hosts are live!'));
});

test('cleanSpeechText keeps spoken takeaway and silently omits mermaid diagram blocks', () => {
  const cleaned = cleanSpeechText(
    'Speaking mid-run splits into stop speaking, steer worker, or stop work.\n\n```mermaid\nflowchart LR\n  A[Voice] --> B[Steer]\n```\n',
  );
  assert.equal(cleaned, 'Speaking mid-run splits into stop speaking, steer worker, or stop work.');
  assert.ok(!cleaned.includes('flowchart'));
  assert.ok(!cleaned.includes('code snippet omitted'));
});

test('extractReadySentences splits streaming deltas on natural boundaries without clipping tiny fragments', () => {
  const [s1, r1] = extractReadySentences('Hello there! How are you doing today? Still typing');
  assert.deepEqual(s1, ['Hello there! How are you doing today?']);
  assert.equal(r1, ' Still typing');
});

test('createSentenceStreamer speaks sentences in order and never double-speaks on flush', async () => {
  const spoken: string[] = [];
  const played: string[] = [];
  const streamer = createSentenceStreamer({
    synthesize: async text => {
      spoken.push(text);
      return { pcm: `PCM:${text}`, rate: 24000 };
    },
    playPcm: pcm => played.push(pcm),
  });
  streamer.pushDelta('First complete sentence right here. ');
  streamer.pushDelta('Second sentence finishes cleanly.');
  streamer.flush('First complete sentence right here. Second sentence finishes cleanly.');
  await new Promise(r => setTimeout(r, 20));
  assert.deepEqual(spoken, ['First complete sentence right here.', 'Second sentence finishes cleanly.']);
  assert.deepEqual(played, ['PCM:First complete sentence right here.', 'PCM:Second sentence finishes cleanly.']);
});

test('barge-in silences late events and stale synthesis without ending the next turn', async () => {
  const jobs: { text: string; finish: () => void }[] = [];
  const played: string[] = [];
  const speaking: boolean[] = [];
  const streamer = createSentenceStreamer({
    synthesize: text => new Promise(resolve => jobs.push({ text, finish: () => resolve({ pcm: text }) })),
    playPcm: pcm => played.push(pcm),
    onSpeakingChange: active => speaking.push(active),
  });
  streamer.flush('Interrupted reply');
  streamer.interrupt();
  streamer.reset(); // late tool event on the interrupted turn
  streamer.pushDelta('This late sentence must never be spoken.');
  streamer.flush('Neither should the late final reply.');
  assert.equal(jobs.length, 1);
  streamer.beginTurn();
  streamer.flush('New answer');
  jobs[0].finish();
  await new Promise<void>(resolve => setImmediate(resolve));
  assert.equal(speaking.at(-1), true);
  assert.deepEqual(played, []);
  jobs[1].finish();
  await new Promise<void>(resolve => setImmediate(resolve));
  assert.deepEqual(played, ['New answer']);
  assert.equal(speaking.at(-1), false);
});
