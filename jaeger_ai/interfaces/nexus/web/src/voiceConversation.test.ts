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
