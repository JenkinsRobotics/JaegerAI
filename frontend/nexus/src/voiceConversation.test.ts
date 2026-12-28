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


test('createSentenceStreamer reset() on barge-in does not let stale synthesis corrupt new generation speaking state', async () => {
  let resolveStale!: (v: { pcm?: string; rate?: number }) => void;
  let resolveFresh!: (v: { pcm?: string; rate?: number }) => void;
  const stalePromise = new Promise<{ pcm?: string; rate?: number }>(r => { resolveStale = r; });
  const freshPromise = new Promise<{ pcm?: string; rate?: number }>(r => { resolveFresh = r; });
  const calls: string[] = [];
  const played: string[] = [];
  const speakingEvents: boolean[] = [];

  const streamer = createSentenceStreamer({
    synthesize: text => {
      calls.push(text);
      return calls.length === 1 ? stalePromise : freshPromise;
    },
    playPcm: pcm => played.push(pcm),
    onSpeakingChange: s => speakingEvents.push(s),
  });

  streamer.pushDelta('Stale sentence before barge-in happened. ');
  streamer.reset();
  streamer.pushDelta('Fresh reply sentence after barge-in. ');

  resolveStale({ pcm: 'PCM:stale', rate: 24000 });
  await new Promise(r => setTimeout(r, 15));

  assert.deepEqual(played, []);
  assert.equal(speakingEvents.at(-1), true);

  resolveFresh({ pcm: 'PCM:fresh', rate: 24000 });
  await new Promise(r => setTimeout(r, 15));

  assert.deepEqual(played, ['PCM:fresh']);
  assert.equal(speakingEvents.at(-1), false);
});
