// Real-time hands-free Voice Conversation engine for Nexus:
// 1. Adaptive Web Audio VAD with 350ms pre-roll ring buffer (zero clipped first words)
// 2. Full-duplex barge-in: speaking over Jaeger interrupts Kokoro playback + active Gateway run
// 3. Ordered sentence-streaming Kokoro TTS: speaks the first sentence in ~1.5-3s instead of
//    waiting for the full turn to finish, stripping markdown so speech sounds natural.
import { pcm16k } from './attach.ts';

export type VoicePhase = 'off' | 'listening' | 'hearing' | 'thinking' | 'speaking';

/** Strip markdown & code syntax so Kokoro TTS reads natural prose instead of punctuation/backticks. */
export function cleanSpeechText(raw: string): string {
  return (raw || '')
    .replace(/```mermaid[\s\S]*?```/gi, ' ')
    .replace(/```[\s\S]*?```/g, ' code snippet omitted. ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/[*_~]+/g, '')
    .replace(/^\s*[-•]\s+/gm, '')
    .replace(/\s*\[(laugh|laughs|chuckle|giggle|sigh|gasp)\]\s*/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Extract complete speakable clauses/sentences from a streaming buffer, returning [readySentences, remainder]. */
export function extractReadySentences(buffer: string, minChars = 22, firstClause = false): [string[], string] {
  const ready: string[] = [];
  let rest = buffer;
  let isFirst = firstClause;
  // Split after sentence-ending punctuation followed by whitespace, or on blank-line paragraph break
  const re = /([\s\S]*?(?:[.!?](?=\s|$)|\n\n))([\s\S]*)/;
  const firstRe = /([\s\S]*?(?:[.!?;:](?=\s|$)|\s—\s|\n))([\s\S]*)/;
  const firstCommaRe = /([\s\S]{14,}?,(?=\s))([\s\S]*)/;
  while (rest.length >= (isFirst ? 10 : minChars)) {
    let m = (isFirst ? firstRe : re).exec(rest);
    if (!m && isFirst && rest.length >= 16) m = firstCommaRe.exec(rest);
    if (!m) break;
    const candidate = m[1].trim();
    const tail = m[2];
    if (!isFirst && candidate.length < minChars && tail.length > 0 && !candidate.endsWith('\n\n')) {
      // Accumulate tiny fragments ("OK.", "1.") with the next sentence for natural cadence
      const m2 = re.exec(tail);
      if (!m2) break;
      const joined = `${candidate} ${m2[1].trim()}`.trim();
      if (joined.length >= minChars) {
        ready.push(joined);
        rest = m2[2];
        continue;
      }
      break;
    }
    if (candidate) {
      ready.push(candidate);
      isFirst = false;
    }
    rest = tail;
  }
  return [ready, rest];
}

export interface SentenceStreamer {
  pushDelta(delta: string): void;
  flush(finalText?: string): void;
  reset(): void;
  interrupt(): void;
  beginTurn(): void;
}

/**
 * Queues Kokoro TTS requests sentence-by-sentence as deltas stream in, playing them in strict
 * order into `playPcm` without ever overlapping or double-speaking on turn completion.
 */
export function createSentenceStreamer(opts: {
  synthesize: (text: string) => Promise<{ pcm?: string; rate?: number }>;
  playPcm: (pcm: string, rate: number) => void;
  onSpeakingChange?: (speaking: boolean) => void;
  maxCharsPerTurn?: number;
}): SentenceStreamer {
  const maxChars = opts.maxCharsPerTurn ?? 1600;
  let gen = 0;
  let rawBuf = '';
  let spokenChars = 0;
  let chain: Promise<void> = Promise.resolve();
  let inflight = 0;
  let interrupted = false;

  const reset = () => {
    gen += 1;
    rawBuf = '';
    spokenChars = 0;
    inflight = 0;
    chain = Promise.resolve();
    opts.onSpeakingChange?.(false);
  };

  const enqueue = (rawSentence: string) => {
    const clean = cleanSpeechText(rawSentence);
    if (!clean || spokenChars >= maxChars) return;
    const remaining = maxChars - spokenChars;
    const clip = clean.length > remaining ? clean.slice(0, remaining) : clean;
    spokenChars += clip.length;
    const myGen = gen;
    inflight += 1;
    opts.onSpeakingChange?.(true);
    // Start synthesis immediately for low latency, but play in strict FIFO order via `chain`
    const synthPromise = opts.synthesize(clip).catch(() => ({ pcm: undefined, rate: undefined }));
    chain = chain.then(async () => {
      try {
        const res = await synthPromise;
        if (myGen === gen && res?.pcm) {
          opts.playPcm(res.pcm, res.rate || 24000);
        }
      } finally {
        if (myGen === gen) {
          inflight -= 1;
          if (inflight === 0) opts.onSpeakingChange?.(false);
        }
      }
    });
  };

  return {
    pushDelta(delta: string) {
      if (!delta || interrupted) return;
      rawBuf += delta;
      const [ready, rest] = extractReadySentences(rawBuf, 22, spokenChars === 0);
      rawBuf = rest;
      for (const s of ready) enqueue(s);
    },
    flush(finalText?: string) {
      if (interrupted) return;
      if (rawBuf.trim()) {
        enqueue(rawBuf);
        rawBuf = '';
      } else if (spokenChars === 0 && finalText?.trim()) {
        // Fallback if backend sent whole reply without streaming deltas
        const [ready, rest] = extractReadySentences(finalText, 24);
        for (const s of ready) enqueue(s);
        if (rest.trim()) enqueue(rest);
      }
    },
    reset,
    interrupt() {
      interrupted = true;
      reset();
    },
    beginTurn() {
      interrupted = false;
      reset();
    },
  };
}

export interface VoiceConversationHandle {
  stop: () => Promise<void>;
  setMuted: (muted: boolean) => void;
}

/**
 * Continuous hands-free VAD microphone session:
 * - Calibrates ambient room noise floor automatically
 * - Keeps a 350ms pre-roll ring buffer so the start of speech is never clipped
 * - Triggers `onBargeIn()` when the user speaks over active TTS playback
 * - Emits complete utterances as 16 kHz mono base64 PCM to `onUtterance(pcm)`
 */
export async function startVoiceConversation(opts: {
  isSpeaking: () => boolean;
  isBusy: () => boolean;
  onUtterance: (pcmBase64: string) => void;
  onBargeIn: () => void;
  onVadState: (state: 'listening' | 'hearing') => void;
  onLevel?: (level: number) => void;
  checkTurn?: (pcm: string, silenceMs: number) => Promise<{ complete: boolean; mode: string }>;
}): Promise<VoiceConversationHandle> {
  const device = localStorage.getItem('jaeger.webui.microphone');
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      ...(device ? { deviceId: { ideal: device } } : {}),
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });
  const ctx = new AudioContext();
  if (ctx.state === 'suspended') await ctx.resume();
  const sampleRate = ctx.sampleRate;
  const src = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(2048, 1, 1);

  const frameMs = (2048 / sampleRate) * 1000;
  const preRollMaxFrames = Math.max(3, Math.ceil(360 / frameMs));
  const preRoll: Float32Array[] = [];
  let speechChunks: Float32Array[] = [];

  let muted = false;
  let closed = false;
  let noiseFloor = 0.008;
  let inSpeech = false;
  let speechMs = 0;
  let silenceMs = 0;
  let consecutiveLoudMs = 0;
  let bargeInCooldownUntil = 0;
  let endpointRevision = 0;
  let endpointSent = false;
  let endpointPending = false;

  const emitUtterance = () => {
    if (!speechChunks.length) return;
    const total = speechChunks.reduce((n, a) => n + a.length, 0);
    const merged = new Float32Array(total);
    let offset = 0;
    for (const chunk of speechChunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    speechChunks = [];
    // Require at least ~260ms of real audio before sending to Whisper STT
    if (total < sampleRate * 0.26) return;
    opts.onUtterance(pcm16k(merged, sampleRate));
  };

  const finishUtterance = () => {
    endpointRevision++;
    endpointSent = false;
    inSpeech = false;
    consecutiveLoudMs = 0;
    silenceMs = 0;
    speechMs = 0;
    opts.onVadState('listening');
    emitUtterance();
  };

  node.onaudioprocess = ev => {
    if (closed || muted) {
      opts.onLevel?.(0);
      return;
    }
    const input = ev.inputBuffer.getChannelData(0);
    let sumSq = 0;
    for (let i = 0; i < input.length; i++) sumSq += input[i] * input[i];
    const rms = Math.sqrt(sumSq / input.length);
    const normLevel = Math.min(1, rms * 10);
    opts.onLevel?.(normLevel);

    const speakingNow = opts.isSpeaking();
    const busyNow = opts.isBusy();
    const baseThresh = Math.max(0.022, noiseFloor * 2.8);
    const bargeThresh = Math.max(0.055, noiseFloor * 4.6);
    const activeThresh = speakingNow ? bargeThresh : baseThresh;

    const copy = new Float32Array(input);
    if (!inSpeech) {
      preRoll.push(copy);
      if (preRoll.length > preRollMaxFrames) preRoll.shift();

      if (rms > activeThresh) {
        consecutiveLoudMs += frameMs;
        const onsetRequiredMs = speakingNow ? 150 : 100;
        if (consecutiveLoudMs >= onsetRequiredMs) {
          // If assistant is currently speaking or busy, trigger instant barge-in!
          if ((speakingNow || busyNow) && Date.now() > bargeInCooldownUntil) {
            bargeInCooldownUntil = Date.now() + 600;
            opts.onBargeIn();
          }
          inSpeech = true;
          speechMs = consecutiveLoudMs;
          silenceMs = 0;
          speechChunks = [...preRoll];
          preRoll.length = 0;
          opts.onVadState('hearing');
        }
      } else {
        consecutiveLoudMs = 0;
        if (!speakingNow) {
          // Slowly adapt ambient noise floor while quiet
          noiseFloor = noiseFloor * 0.96 + Math.min(rms, 0.03) * 0.04;
        }
      }
      return;
    }

    // Currently capturing active user speech
    speechChunks.push(copy);
    speechMs += frameMs;
    if (rms > baseThresh * 0.78) {
      if (silenceMs > 0) {
        endpointRevision++;
        endpointSent = false;
      }
      silenceMs = 0;
    } else {
      silenceMs += frameMs;
    }

    if (opts.checkTurn && silenceMs >= 260 && !endpointSent && !endpointPending) {
      endpointSent = endpointPending = true;
      const revision = endpointRevision;
      const parts = speechChunks.slice(-Math.ceil(8000 / frameMs));
      const tail = new Float32Array(parts.reduce((n, part) => n + part.length, 0));
      let at = 0;
      for (const part of parts) { tail.set(part, at); at += part.length; }
      void opts.checkTurn(pcm16k(tail, sampleRate), silenceMs).then(result => {
        if (!closed && !muted && inSpeech && revision === endpointRevision && result.complete) finishUtterance();
      }).catch(() => { /* Retain RMS timeout if the local endpoint is unavailable. */ })
        .finally(() => { endpointPending = false; });
    }
    if (silenceMs >= 550 || speechMs >= 25_000) {
      finishUtterance();
    }
  };

  src.connect(node);
  node.connect(ctx.destination);
  opts.onVadState('listening');

  return {
    setMuted(m: boolean) {
      muted = Boolean(m);
      if (muted && inSpeech) {
        endpointRevision++;
        endpointSent = false;
        inSpeech = false;
        speechChunks = [];
        consecutiveLoudMs = 0;
        opts.onVadState('listening');
      }
    },
    async stop() {
      if (closed) return;
      closed = true;
      opts.onLevel?.(0);
      try { node.disconnect(); } catch { /* ignore */ }
      try { src.disconnect(); } catch { /* ignore */ }
      stream.getTracks().forEach(t => { try { t.stop(); } catch { /* ignore */ } });
      try { await ctx.close(); } catch { /* ignore */ }
    },
  };
}
