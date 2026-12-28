import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  cleanSpeechText,
  createSentenceStreamer,
  createSpeakStreamPlayer,
  extractReadySentences,
  pcm16Base64ToWavBlob,
  type SpeakStreamSocketLike,
} from './voiceConversation.ts';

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

test('pcm16Base64ToWavBlob builds a valid 16 kHz mono PCM16 RIFF WAV header', async () => {
  const pcm = new Uint8Array([1, 0, 2, 0, 3, 0, 4, 0]);
  const b64 = btoa(String.fromCharCode(...pcm));
  const blob = pcm16Base64ToWavBlob(b64, 16000);
  assert.equal(blob.type, 'audio/wav');
  const ab = await blob.arrayBuffer();
  assert.equal(ab.byteLength, 44 + pcm.length);
  const view = new DataView(ab);
  assert.equal(String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3)), 'RIFF');
  assert.equal(String.fromCharCode(view.getUint8(8), view.getUint8(9), view.getUint8(10), view.getUint8(11)), 'WAVE');
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(34, true), 16);
  assert.equal(view.getUint32(40, true), pcm.length);
});

test('createSpeakStreamPlayer streams PCM chunks over WS and sends barge_in immediately', async () => {
  const sentFrames: string[] = [];
  const played: Array<{ pcm: string; rate: number }> = [];
  let stopCount = 0;
  let fakeWs!: SpeakStreamSocketLike;

  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(data: string) { sentFrames.push(data); },
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: (pcm, rate) => played.push({ pcm, rate }),
    stopPlayback: () => { stopCount += 1; },
  });

  const speakPromise = player.speakSentence('Hello Matthew, streaming now.', 'af_heart');
  await new Promise(r => setTimeout(r, 10));
  assert.equal(sentFrames.length, 1);
  assert.deepEqual(JSON.parse(sentFrames[0]), {
    type: 'speak',
    text: 'Hello Matthew, streaming now.',
    voice: 'af_heart',
    format: 'pcm',
    request_id: 'req-1',
  });

  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'meta', sample_rate: 24000 }) } as MessageEvent);
  fakeWs.onmessage?.({ data: new Uint8Array([1, 0, 2, 0]).buffer } as MessageEvent);
  assert.equal(played.length, 1);
  assert.equal(played[0].rate, 24000);

  // Trigger barge-in mid-stream
  player.bargeIn();
  await speakPromise;
  assert.equal(stopCount, 1);
  assert.deepEqual(JSON.parse(sentFrames[1]), { type: 'barge_in' });

  // Stale chunk after barge-in must be ignored
  fakeWs.onmessage?.({ data: new Uint8Array([9, 0, 9, 0]).buffer } as MessageEvent);
  assert.equal(played.length, 1);
  player.close();
});


test('multi-sentence speakSentence waits for sentence 1 before sending sentence 2 and speaking returns to false', async () => {
  const sentFrames: string[] = [];
  const speakingEvents: boolean[] = [];
  let fakeWs!: SpeakStreamSocketLike;

  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(data: string) { sentFrames.push(data); },
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });

  const streamer = createSentenceStreamer({
    synthesize: async (sentence) => {
      await player.speakSentence(sentence, 'af_heart');
      return {};
    },
    playPcm: () => {},
    onSpeakingChange: (s) => speakingEvents.push(s),
  });

  streamer.pushDelta('First sentence is definitely long enough to emit right away. ');
  streamer.pushDelta('Second sentence is also long enough to emit right away. ');
  streamer.flush();
  await new Promise((r) => setTimeout(r, 20));

  const speaksBeforeDone = sentFrames.filter((f) => JSON.parse(f).type === 'speak');
  assert.equal(speaksBeforeDone.length, 1);
  assert.equal(JSON.parse(speaksBeforeDone[0]).text, 'First sentence is definitely long enough to emit right away.');

  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'done' }) } as MessageEvent);
  await new Promise((r) => setTimeout(r, 20));
  const speaksAfterFirst = sentFrames.filter((f) => JSON.parse(f).type === 'speak');
  assert.equal(speaksAfterFirst.length, 2);
  assert.equal(JSON.parse(speaksAfterFirst[1]).text, 'Second sentence is also long enough to emit right away.');

  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'done' }) } as MessageEvent);
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(speakingEvents.at(-1), false);
  player.close();
});

test('bargeIn clears queued speakSentence calls so later sentences are never sent', async () => {
  const sentFrames: string[] = [];
  let fakeWs!: SpeakStreamSocketLike;
  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(data: string) { sentFrames.push(data); },
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });

  const first = player.speakSentence('First sentence is definitely long enough to emit right away.');
  const second = player.speakSentence('Second sentence is also long enough to emit right away.');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(sentFrames.filter((f) => JSON.parse(f).type === 'speak').length, 1);

  player.bargeIn();
  await Promise.all([first, second]);
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(sentFrames.filter((f) => JSON.parse(f).type === 'speak').length, 1);
  assert.deepEqual(JSON.parse(sentFrames.at(-1)!), { type: 'barge_in' });
  player.close();
});

test('HTTP fallback speakSentence serializes sentences instead of aborting the first', async () => {
  const started: string[] = [];
  let releaseFirst!: () => void;
  const firstGate = new Promise<void>((resolve) => { releaseFirst = resolve; });
  const player = createSpeakStreamPlayer({
    fallbackSpeak: async (text) => {
      started.push(text);
      if (started.length === 1) await firstGate;
      return { pcm: 'AAAA', rate: 24000 };
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });
  const first = player.speakSentence('First sentence is definitely long enough to emit right away.');
  const second = player.speakSentence('Second sentence is also long enough to emit right away.');
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(started, ['First sentence is definitely long enough to emit right away.']);
  releaseFirst();
  await Promise.all([first, second]);
  assert.deepEqual(started, [
    'First sentence is definitely long enough to emit right away.',
    'Second sentence is also long enough to emit right away.',
  ]);
  player.close();
});


test('late cancelled frame after bargeIn does not prematurely resolve the next sentence (R-1)', async () => {
  const sentFrames: string[] = [];
  let fakeWs!: SpeakStreamSocketLike;

  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(data: string) { sentFrames.push(data); },
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });

  // Sentence 1 starts and is interrupted by bargeIn().
  const s1 = player.speakSentence('Sentence one before barge-in.', 'af_heart');
  await new Promise((r) => setTimeout(r, 15));
  player.bargeIn();
  await s1;

  // Sentence 2 starts immediately on the same persistent socket.
  let s2Resolved = false;
  const s2 = player.speakSentence('Sentence two after barge-in.', 'af_heart').then(() => {
    s2Resolved = true;
  });
  await new Promise((r) => setTimeout(r, 15));
  const speakFrames = sentFrames.map((f) => JSON.parse(f)).filter((f) => f.type === 'speak');
  assert.equal(speakFrames.length, 2);
  assert.equal(speakFrames[0].request_id, 'req-1');
  assert.equal(speakFrames[1].request_id, 'req-2');

  // Case A: untagged late cancelled arrives BEFORE sentence 2's meta frame -> must be ignored.
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'cancelled' }) } as MessageEvent);
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(s2Resolved, false);

  // Sentence 2's meta arrives, followed by a stale tagged cancelled from req-1 -> must still be ignored.
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'meta', sample_rate: 24000, request_id: 'req-2' }) } as MessageEvent);
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'cancelled', request_id: 'req-1' }) } as MessageEvent);
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(s2Resolved, false);

  // Sentence 2's own done frame resolves it cleanly.
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'done', request_id: 'req-2' }) } as MessageEvent);
  await s2;
  assert.equal(s2Resolved, true);
  player.close();
});

test('untagged cancelled after the next sentence meta does not resolve that sentence early (D-1)', async () => {
  const sentFrames: string[] = [];
  let fakeWs!: SpeakStreamSocketLike;

  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(data: string) { sentFrames.push(data); },
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });

  const s1 = player.speakSentence('Sentence one before barge-in.', 'af_heart');
  await new Promise((r) => setTimeout(r, 15));
  player.bargeIn();
  await s1;
  player.bargeIn();

  let s2Resolved = false;
  const s2 = player.speakSentence('Sentence two after barge-in.', 'af_heart').then(() => {
    s2Resolved = true;
  });
  await new Promise((r) => setTimeout(r, 15));

  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'meta', sample_rate: 24000, request_id: 'req-2' }) } as MessageEvent);
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'cancelled' }) } as MessageEvent);
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(s2Resolved, false);

  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'done' }) } as MessageEvent);
  await s2;
  assert.equal(s2Resolved, true);
  player.close();
});

test('cancelled tagged with this sentence request_id ends it', async () => {
  let fakeWs!: SpeakStreamSocketLike;
  const player = createSpeakStreamPlayer({
    openSocket: () => {
      fakeWs = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send() {},
        close() { fakeWs.readyState = 3; },
      };
      queueMicrotask(() => {
        fakeWs.readyState = 1;
        fakeWs.onopen?.({} as never);
      });
      return fakeWs;
    },
    playPcm: () => {},
    stopPlayback: () => {},
  });
  let resolved = false;
  const p = player.speakSentence('Sentence cancelled by its own id.', 'af_heart').then(() => { resolved = true; });
  await new Promise((r) => setTimeout(r, 15));
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'meta', sample_rate: 24000 }) } as MessageEvent);
  fakeWs.onmessage?.({ data: JSON.stringify({ type: 'cancelled', request_id: 'req-1' }) } as MessageEvent);
  await p;
  assert.equal(resolved, true);
  player.close();
});

