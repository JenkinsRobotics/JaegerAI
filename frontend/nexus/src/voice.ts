// Her voice: each spoken sentence (an `audio` event: 16-bit PCM, base64, at `rate`) queued and played in order.
// Provides both pre-analyzed 50 ms lookahead vowel/emphasis tracks (`current()`) AND real-time
// spectral formant 5-vowel lip-sync (`vowels()`) directly from Web Audio FFT for any live audio stream.
import { analyze } from './vrm/voice.js';

/** The clip playing now and how far into it, for lip sync (its track is Jaeger Avatar's voice analysis, made on first use). */
export type Playing = { id: number; t: number; track: ReturnType<typeof analyze> };

export interface LiveVowels {
  aa: number;
  ee: number;
  ih: number;
  oh: number;
  ou: number;
  energy: number;
}

const ZERO_VOWELS: LiveVowels = { aa: 0, ee: 0, ih: 0, oh: 0, ou: 0, energy: 0 };

/**
 * Real-time formant-band vowel classifier (pure function, zero WASM, works in every browser & WKWebView).
 * Maps FFT byte magnitudes (0..255) across F1/F2 acoustic bands onto normalized VRM/2D vowel weights.
 */
export function estimateFormantVowels(bins: Uint8Array, sampleRate: number, fftSize: number): LiveVowels {
  if (!bins.length || sampleRate <= 0 || fftSize <= 0) return ZERO_VOWELS;
  const hzPerBin = sampleRate / fftSize;
  const band = (loHz: number, hiHz: number) => {
    const a = Math.max(1, Math.floor(loHz / hzPerBin));
    const b = Math.min(bins.length - 1, Math.ceil(hiHz / hzPerBin));
    if (b < a) return 0;
    let sum = 0;
    for (let i = a; i <= b; i++) sum += bins[i] / 255;
    return sum / (b - a + 1);
  };

  const low = band(220, 560);       // F1 low (ou / oh / ih)
  const midLow = band(560, 1050);   // F1 high (aa / oh)
  const mid = band(1050, 1850);     // F2 mid (aa / ee)
  const high = band(1850, 3100);    // F2 high (ih / ee)
  const sib = band(3100, 6200);     // fricatives / dental clarity

  const rawEnergy = Math.min(1, (low * 0.25 + midLow * 0.35 + mid * 0.25 + high * 0.15) * 2.4);
  if (rawEnergy < 0.04) return ZERO_VOWELS;

  const norm = Math.max(0.08, low + midLow + mid + high);
  const clamp01 = (x: number) => Math.max(0, Math.min(1, x));
  return {
    aa: clamp01(((midLow * 1.35 + mid * 0.45) / norm) * rawEnergy * 1.45),
    oh: clamp01(((low * 0.75 + midLow * 0.85 - high * 0.35) / norm) * rawEnergy * 1.35),
    ou: clamp01(((low * 1.35 - mid * 0.3 - high * 0.4) / norm) * rawEnergy * 1.35),
    ee: clamp01(((mid * 0.75 + high * 0.95 - low * 0.25) / norm) * rawEnergy * 1.3),
    ih: clamp01(((high * 1.15 + sib * 0.55 - midLow * 0.25) / norm) * rawEnergy * 1.35),
    energy: rawEnergy,
  };
}

export function voice() {
  let ctx: AudioContext | null = null, at = 0, meter: AnalyserNode | null = null, made = 0;
  const live = new Set<AudioBufferSourceNode>();
  const wave = new Float32Array(512);
  const freq = new Uint8Array(512);
  let smoothVowels: LiveVowels = { ...ZERO_VOWELS };
  let clips: { id: number; start: number; end: number; pcm: Float32Array; rate: number; track?: Playing['track'] }[] = [];
  return {
    current(): Playing | null {
      if (!ctx) return null;
      const now = ctx.currentTime;
      clips = clips.filter(c => c.end > now);
      const c = clips.find(c => now >= c.start);
      if (!c) return null;
      c.track ??= analyze(c.pcm, c.rate);
      return { id: c.id, t: now - c.start, track: c.track };
    },
    level() {   // how loud she is right now (RMS), for the face's mouth
      if (!meter || !live.size) return 0;
      meter.getFloatTimeDomainData(wave);
      return Math.sqrt(wave.reduce((s, x) => s + x * x, 0) / wave.length);
    },
    vowels(): LiveVowels {   // real-time 5-vowel formant estimator for any live audio stream
      if (!meter || !ctx || !live.size) {
        smoothVowels = { ...ZERO_VOWELS };
        return smoothVowels;
      }
      meter.getByteFrequencyData(freq);
      const raw = estimateFormantVowels(freq, ctx.sampleRate, meter.fftSize);
      const k = 0.42;
      smoothVowels = {
        aa: smoothVowels.aa + (raw.aa - smoothVowels.aa) * k,
        ee: smoothVowels.ee + (raw.ee - smoothVowels.ee) * k,
        ih: smoothVowels.ih + (raw.ih - smoothVowels.ih) * k,
        oh: smoothVowels.oh + (raw.oh - smoothVowels.oh) * k,
        ou: smoothVowels.ou + (raw.ou - smoothVowels.ou) * k,
        energy: smoothVowels.energy + (raw.energy - smoothVowels.energy) * k,
      };
      return smoothVowels;
    },
    unlock() {
      if (!ctx) {
        ctx = new AudioContext();
        meter = ctx.createAnalyser();
        meter.fftSize = 1024;
        meter.smoothingTimeConstant = 0.45;
        meter.connect(ctx.destination);
      }
      if (ctx.state === 'suspended') void ctx.resume();
    },
    play(pcm: string, rate: number) {
      if (!ctx) {
        ctx = new AudioContext();
        meter = ctx.createAnalyser();
        meter.fftSize = 1024;
        meter.smoothingTimeConstant = 0.45;
        meter.connect(ctx.destination);
      }
      if (ctx.state === 'suspended') void ctx.resume();   // WebKit starts it paused; no click is needed to resume
      const bytes = Uint8Array.from(atob(pcm), c => c.charCodeAt(0));
      const n = bytes.length >> 1, view = new DataView(bytes.buffer), buf = ctx.createBuffer(1, n, rate), ch = buf.getChannelData(0);
      for (let i = 0; i < n; i++) ch[i] = view.getInt16(i * 2, true) / 32768;
      const src = ctx.createBufferSource();
      src.buffer = buf; src.connect(meter!);
      at = Math.max(at, ctx.currentTime + 0.05); src.start(at);
      clips.push({ id: ++made, start: at, end: at + buf.duration, pcm: ch, rate });
      at += buf.duration;
      live.add(src); src.onended = () => live.delete(src);
    },
    playing: () => live.size > 0,
    /** Resolves once everything queued has played. */
    idle(): Promise<void> {
      return new Promise(ok => { const check = () => (live.size ? setTimeout(check, 100) : ok()); check(); });
    },
    dispose() {
      this.stop();
      if (ctx) void ctx.close();
      ctx = null;
      meter = null;
    },
    stop() {
      live.forEach(s => { try { s.stop(); } catch { /* already ended */ } });
      live.clear(); clips = []; at = 0; smoothVowels = { ...ZERO_VOWELS };
    },
  };
}

export type VoiceSpeaker = ReturnType<typeof voice>;

let _sharedSpeaker: VoiceSpeaker | null = null;

/** Shared Web Audio PCM speaker driving both Nexus chat TTS and AvatarPanel lip-sync. */
export function getSharedSpeaker(): VoiceSpeaker {
  if (!_sharedSpeaker) _sharedSpeaker = voice();
  return _sharedSpeaker;
}
