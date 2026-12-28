// Real-time hands-free Full-Duplex Voice Conversation engine for Nexus:
// 1. AudioWorkletNode capture (with clean ScriptProcessorNode fallback) + adaptive Web Audio VAD
//    with 350ms pre-roll ring buffer (zero clipped first words)
// 2. Full-duplex barge-in: speaking over Jaeger interrupts Kokoro PCM playback + active Gateway run
// 3. Ordered sentence-streaming Kokoro MLX TTS over /api/audio/speak-stream WebSocket (with HTTP fallback)
import { pcm16k } from './attach.ts';

export type VoicePhase = 'off' | 'listening' | 'hearing' | 'thinking' | 'speaking';

/** Strip markdown & code syntax so Kokoro TTS reads natural prose instead of punctuation/backticks. */
export function cleanSpeechText(raw: string): string {
  return (raw || '')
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

/** Extract complete speakable sentences from a streaming buffer, returning [readySentences, remainder]. */
export function extractReadySentences(buffer: string, minChars = 28): [string[], string] {
  const ready: string[] = [];
  let rest = buffer;
  const re = /([\s\S]*?(?:[.!?](?=\s|$)|\n\n))([\s\S]*)/;
  while (rest.length >= minChars) {
    const m = re.exec(rest);
    if (!m) break;
    const candidate = m[1].trim();
    const tail = m[2];
    if (candidate.length < minChars && tail.length > 0 && !candidate.endsWith('\n\n')) {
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
    if (candidate) ready.push(candidate);
    rest = tail;
  }
  return [ready, rest];
}

/** Wrap base64-encoded 16-bit little-endian mono PCM into a standard RIFF WAV Blob (zero ffmpeg needed on gateway). */
export function pcm16Base64ToWavBlob(pcmBase64: string, sampleRate = 16000): Blob {
  const raw = atob(pcmBase64);
  const pcmLen = raw.length;
  const buf = new ArrayBuffer(44 + pcmLen);
  const view = new DataView(buf);
  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + pcmLen, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeStr(36, 'data');
  view.setUint32(40, pcmLen, true);
  const out = new Uint8Array(buf, 44);
  for (let i = 0; i < pcmLen; i++) out[i] = raw.charCodeAt(i);
  return new Blob([buf], { type: 'audio/wav' });
}

function bytesToBase64(bytes: Uint8Array): string {
  let out = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    out += String.fromCharCode(...bytes.subarray(i, i + step));
  }
  return btoa(out);
}

export interface SentenceStreamer {
  pushDelta(delta: string): void;
  flush(finalText?: string): void;
  reset(): void;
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

  const enqueue = (rawSentence: string) => {
    const clean = cleanSpeechText(rawSentence);
    if (!clean || spokenChars >= maxChars) return;
    const remaining = maxChars - spokenChars;
    const clip = clean.length > remaining ? clean.slice(0, remaining) : clean;
    spokenChars += clip.length;
    const myGen = gen;
    inflight += 1;
    opts.onSpeakingChange?.(true);
    const synthPromise = opts.synthesize(clip).catch(() => ({ pcm: undefined, rate: undefined }));
    chain = chain.then(async () => {
      try {
        const res = await synthPromise;
        if (myGen === gen && res?.pcm) {
          opts.playPcm(res.pcm, res.rate || 24000);
        }
      } finally {
        if (myGen === gen) {
          inflight = Math.max(0, inflight - 1);
          if (inflight === 0) {
            opts.onSpeakingChange?.(false);
          }
        }
      }
    });
  };

  return {
    pushDelta(delta: string) {
      if (!delta) return;
      rawBuf += delta;
      const [ready, rest] = extractReadySentences(rawBuf);
      rawBuf = rest;
      for (const s of ready) enqueue(s);
    },
    flush(finalText?: string) {
      if (rawBuf.trim()) {
        enqueue(rawBuf);
        rawBuf = '';
      } else if (spokenChars === 0 && finalText?.trim()) {
        const [ready, rest] = extractReadySentences(finalText, 24);
        for (const s of ready) enqueue(s);
        if (rest.trim()) enqueue(rest);
      }
    },
    reset() {
      gen += 1;
      rawBuf = '';
      spokenChars = 0;
      inflight = 0;
      chain = Promise.resolve();
      opts.onSpeakingChange?.(false);
    },
  };
}

export interface SpeakStreamSocketLike {
  readyState: number;
  binaryType?: string;
  onopen: ((ev: never) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onerror: ((ev: never) => void) | null;
  onclose: ((ev: never) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface SpeakStreamPlayer {
  speakSentence(text: string, voice?: string): Promise<void>;
  bargeIn(): void;
  close(): void;
}

/**
 * Streaming Kokoro MLX TTS client over /api/audio/speak-stream WebSocket:
 * - Plays incremental 24 kHz mono PCM16 binary chunks directly into `playPcm` as Kokoro generates them
 * - Sends `{ type: "barge_in" }` over the WS and immediately stops local playback on interruption
 * - Falls back cleanly to HTTP `fallbackSpeak` if the WebSocket cannot connect
 */
export function createSpeakStreamPlayer(opts: {
  openSocket?: () => SpeakStreamSocketLike;
  fallbackSpeak?: (text: string, voice?: string, signal?: AbortSignal) => Promise<{ pcm?: string; rate?: number }>;
  playPcm: (pcmBase64: string, rate: number) => void;
  stopPlayback: () => void;
}): SpeakStreamPlayer {
  let ws: SpeakStreamSocketLike | null = null;
  let wsReady: Promise<SpeakStreamSocketLike | null> | null = null;
  let gen = 0;
  let httpAbort: AbortController | null = null;
  let activeResolve: (() => void) | null = null;
  let activeRate = 24000;
  let activeTailByte: number | null = null;

  const finishActive = () => {
    activeTailByte = null;
    const done = activeResolve;
    activeResolve = null;
    done?.();
  };

  const dropSocket = () => {
    if (ws) {
      ws.onopen = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.onclose = null;
      try { ws.close(); } catch { /* already closed */ }
    }
    ws = null;
    wsReady = null;
    finishActive();
  };

  const ensureSocket = (): Promise<SpeakStreamSocketLike | null> => {
    if (!opts.openSocket) return Promise.resolve(null);
    if (ws && ws.readyState === 1) return Promise.resolve(ws);
    if (wsReady) return wsReady;
    wsReady = new Promise<SpeakStreamSocketLike | null>((resolve) => {
      let sock: SpeakStreamSocketLike;
      try {
        sock = opts.openSocket!();
      } catch {
        wsReady = null;
        resolve(null);
        return;
      }
      sock.binaryType = 'arraybuffer';
      let settled = false;
      const settle = (value: SpeakStreamSocketLike | null) => {
        if (settled) return;
        settled = true;
        resolve(value);
      };
      sock.onopen = () => {
        ws = sock;
        settle(sock);
      };
      sock.onerror = () => {
        if (!settled) {
          ws = null;
          wsReady = null;
          settle(null);
        }
        finishActive();
      };
      sock.onclose = () => {
        if (ws === sock) {
          ws = null;
          wsReady = null;
        }
        if (!settled) settle(null);
        finishActive();
      };
    });
    return wsReady;
  };

  let speakChain: Promise<void> = Promise.resolve();
  let nextReqId = 0;

  const speakOne = async (clean: string, voice: string, myGen: number): Promise<void> => {
      if (myGen !== gen) return;
      const sock = await ensureSocket();
      if (myGen !== gen) return;
      if (sock && sock.readyState === 1) {
        const reqId = `req-${++nextReqId}`;
        let metaReceived = false;
        activeRate = 24000;
        activeTailByte = null;
        await new Promise<void>((resolve) => {
          activeResolve = resolve;
          sock.onmessage = (ev) => {
            if (myGen !== gen) {
              finishActive();
              return;
            }
            const data = ev.data;
            if (typeof data === 'string') {
              try {
                const msg = JSON.parse(data) as {
                  type?: string;
                  sample_rate?: number;
                  request_id?: string | number;
                };
                const frameId = msg.request_id == null || msg.request_id === '' ? '' : String(msg.request_id);
                if (frameId && frameId !== reqId) {
                  return;
                }
                if (msg.type === 'meta') {
                  metaReceived = true;
                  if (typeof msg.sample_rate === 'number') {
                    activeRate = msg.sample_rate;
                  }
                } else if (msg.type === 'cancelled') {
                  // Every speak from this client is tagged with reqId. An untagged
                  // cancelled (idle barge_in ack, or a legacy frame) cannot be
                  // attributed to this sentence, so it must never end it early.
                  if (frameId === reqId) {
                    finishActive();
                  }
                } else if (msg.type === 'done' || msg.type === 'error') {
                  // Legacy servers omit request_id on done/error; those still finish.
                  finishActive();
                }
              } catch { /* ignore malformed frame */ }
              return;
            }
            const pushBytes = (raw: Uint8Array) => {
              if (myGen !== gen || !raw.length) return;
              let bytes = raw;
              if (activeTailByte !== null) {
                const merged = new Uint8Array(raw.length + 1);
                merged[0] = activeTailByte;
                merged.set(raw, 1);
                activeTailByte = null;
                bytes = merged;
              }
              if (bytes.length % 2 === 1) {
                activeTailByte = bytes[bytes.length - 1];
                bytes = bytes.subarray(0, bytes.length - 1);
              }
              if (bytes.length >= 2) {
                opts.playPcm(bytesToBase64(bytes), activeRate);
              }
            };
            if (data instanceof ArrayBuffer) {
              pushBytes(new Uint8Array(data));
            } else if (ArrayBuffer.isView(data)) {
              pushBytes(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
            } else if (typeof Blob !== 'undefined' && data instanceof Blob) {
              void data.arrayBuffer().then((ab) => pushBytes(new Uint8Array(ab)));
            }
          };
          try {
            sock.send(JSON.stringify({ type: 'speak', text: clean, voice, format: 'pcm', request_id: reqId }));
          } catch {
            dropSocket();
          }
        });
        return;
      }

      if (opts.fallbackSpeak) {
        httpAbort?.abort();
        const ctl = new AbortController();
        httpAbort = ctl;
        try {
          const res = await opts.fallbackSpeak(clean, voice, ctl.signal);
          if (myGen === gen && res?.pcm) {
            opts.playPcm(res.pcm, res.rate || 24000);
          }
        } catch { /* aborted or unavailable */ }
      }
  };

  return {
    speakSentence(text: string, voice = ''): Promise<void> {
      const clean = cleanSpeechText(text);
      if (!clean) return Promise.resolve();
      const myGen = gen;
      const run = speakChain.then(() => speakOne(clean, voice, myGen));
      speakChain = run.then(() => undefined, () => undefined);
      return run;
    },

    bargeIn() {
      gen += 1;
      httpAbort?.abort();
      httpAbort = null;
      opts.stopPlayback();
      if (ws && ws.readyState === 1) {
        try { ws.send(JSON.stringify({ type: 'barge_in' })); } catch { /* ignore */ }
      }
      finishActive();
    },

    close() {
      gen += 1;
      httpAbort?.abort();
      httpAbort = null;
      opts.stopPlayback();
      dropSocket();
    },
  };
}

export interface VoiceConversationHandle {
  stop: () => Promise<void>;
  setMuted: (muted: boolean) => void;
  flushUtterance: () => void;
  readonly captureBackend: 'worklet' | 'script_processor';
}

const VAD_WORKLET_SOURCE = `
class JaegerVadCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = new Float32Array(2048);
    this._offset = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || !channel.length) return true;
    let i = 0;
    while (i < channel.length) {
      const take = Math.min(channel.length - i, 2048 - this._offset);
      this._buf.set(channel.subarray(i, i + take), this._offset);
      this._offset += take;
      i += take;
      if (this._offset >= 2048) {
        const frame = this._buf;
        this._buf = new Float32Array(2048);
        this._offset = 0;
        this.port.postMessage(frame, [frame.buffer]);
      }
    }
    return true;
  }
}
registerProcessor('jaeger-vad-capture', JaegerVadCaptureProcessor);
`;

/**
 * Continuous hands-free VAD microphone session:
 * - Uses AudioWorkletNode (off-main-thread capture) with clean fallback to ScriptProcessorNode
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
}): Promise<VoiceConversationHandle> {
  const device = typeof localStorage !== 'undefined' ? localStorage.getItem('jaeger.webui.microphone') : null;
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
  const silentSink = ctx.createGain();
  silentSink.gain.value = 0;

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
    if (total < sampleRate * 0.26) return;
    opts.onUtterance(pcm16k(merged, sampleRate));
  };

  const processFrame = (input: Float32Array) => {
    if (closed || muted) {
      opts.onLevel?.(0);
      return;
    }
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
        const onsetRequiredMs = speakingNow ? 220 : 140;
        if (consecutiveLoudMs >= onsetRequiredMs) {
          inSpeech = true;
          speechMs = consecutiveLoudMs;
          silenceMs = 0;
          speechChunks = preRoll.slice();
          preRoll.length = 0;
          if ((speakingNow || busyNow) && Date.now() >= bargeInCooldownUntil) {
            bargeInCooldownUntil = Date.now() + 900;
            opts.onBargeIn();
          }
          opts.onVadState('hearing');
        }
      } else {
        consecutiveLoudMs = 0;
        if (!speakingNow) {
          noiseFloor = noiseFloor * 0.96 + rms * 0.04;
          if (noiseFloor < 0.004) noiseFloor = 0.004;
          if (noiseFloor > 0.03) noiseFloor = 0.03;
        }
      }
      return;
    }

    speechChunks.push(copy);
    speechMs += frameMs;
    if (rms > baseThresh * 0.78) {
      silenceMs = 0;
    } else {
      silenceMs += frameMs;
    }

    const silenceNeededMs = speechMs > 1600 ? 780 : 950;
    if (silenceMs >= silenceNeededMs || speechMs >= 16000) {
      inSpeech = false;
      consecutiveLoudMs = 0;
      silenceMs = 0;
      speechMs = 0;
      opts.onVadState('listening');
      emitUtterance();
    }
  };

  let captureBackend: 'worklet' | 'script_processor' = 'script_processor';
  let workletNode: AudioWorkletNode | null = null;
  let scriptNode: ScriptProcessorNode | null = null;
  let workletUrl: string | null = null;

  const canUseWorklet =
    typeof AudioWorkletNode !== 'undefined' &&
    Boolean(ctx.audioWorklet) &&
    typeof URL !== 'undefined' &&
    typeof URL.createObjectURL === 'function';

  if (canUseWorklet) {
    try {
      workletUrl = URL.createObjectURL(new Blob([VAD_WORKLET_SOURCE], { type: 'application/javascript' }));
      await ctx.audioWorklet.addModule(workletUrl);
      workletNode = new AudioWorkletNode(ctx, 'jaeger-vad-capture', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        channelCount: 1,
      });
      workletNode.port.onmessage = (ev: MessageEvent<Float32Array>) => {
        if (ev.data instanceof Float32Array) processFrame(ev.data);
      };
      src.connect(workletNode);
      workletNode.connect(silentSink);
      silentSink.connect(ctx.destination);
      captureBackend = 'worklet';
    } catch {
      if (workletUrl) {
        URL.revokeObjectURL(workletUrl);
        workletUrl = null;
      }
      workletNode = null;
    }
  }

  if (!workletNode) {
    scriptNode = ctx.createScriptProcessor(2048, 1, 1);
    scriptNode.onaudioprocess = (ev) => {
      processFrame(ev.inputBuffer.getChannelData(0));
    };
    src.connect(scriptNode);
    scriptNode.connect(silentSink);
    silentSink.connect(ctx.destination);
    captureBackend = 'script_processor';
  }

  opts.onVadState('listening');

  return {
    captureBackend,
    setMuted(m: boolean) {
      muted = m;
      if (m) {
        inSpeech = false;
        consecutiveLoudMs = 0;
        speechChunks = [];
        preRoll.length = 0;
        opts.onLevel?.(0);
      }
    },
    flushUtterance() {
      if (closed || !inSpeech) return;
      inSpeech = false;
      consecutiveLoudMs = 0;
      silenceMs = 0;
      speechMs = 0;
      opts.onVadState('listening');
      emitUtterance();
    },
    async stop() {
      closed = true;
      inSpeech = false;
      consecutiveLoudMs = 0;
      speechChunks = [];
      preRoll.length = 0;
      opts.onLevel?.(0);
      try { src.disconnect(); } catch { /* ignore */ }
      if (workletNode) {
        workletNode.port.onmessage = null;
        try { workletNode.disconnect(); } catch { /* ignore */ }
        workletNode = null;
      }
      if (scriptNode) {
        scriptNode.onaudioprocess = null;
        try { scriptNode.disconnect(); } catch { /* ignore */ }
        scriptNode = null;
      }
      if (workletUrl) {
        URL.revokeObjectURL(workletUrl);
        workletUrl = null;
      }
      try { silentSink.disconnect(); } catch { /* ignore */ }
      stream.getTracks().forEach(t => { try { t.stop(); } catch { /* ignore */ } });
      try { await ctx.close(); } catch { /* ignore */ }
    },
  };
}
