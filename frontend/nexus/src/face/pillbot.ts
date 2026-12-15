// Original B-Bot–inspired "Pill-Bot / Translator" built-in default anchor for JaegerAI.
//
// Zero-WebGL 2D Canvas renderer driven directly by AvatarRigFrame + AffectEngine (PAD + FACS)
// + Kokoro 5-vowel visemes (aa / ee / ih / oh / ou):
// - Auto-adapts seamlessly between Dark Mode and Light Mode (or explicit ~/.jaeger/look.json overrides)
// - Sculpted 3D-shaded frosted-pearl / ceramic / obsidian capsule silhouette floating over a living PAD depth field
// - Minimalist vertical pill eyes + expressive line/D-mouth with subtle micro-LED matrix texture
// - Optional latency/thinking/offline progressive pixelation & crisp horizontal scanline glitch-blinks
// - Live dual-layer harmonic translation voice wave underneath when speaking or deliberating.

import type { AvatarRigFrame } from '../avatarDriver.ts';
import { mouthShape, waveLine } from './jp01.js';

const clamp = (v: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, Number.isFinite(v) ? v : lo));
const mix = (a: number, b: number, u: number) => a + (b - a) * u;

export type ShellMode = 'auto' | 'ceramic' | 'pearl' | 'obsidian';
export type PillBotFramingMode = 'auto' | 'full' | 'close';

export interface PillBotTheme {
  shellMode: ShellMode;
  framing: PillBotFramingMode;
  shellColor?: [number, number, number];
  eyeColor?: [number, number, number];
  accentColor: [number, number, number];
  secondaryAccent: [number, number, number];
  pixelDensity: number;        // 0 = smooth vector, 0.35 = crisp subtle micro-LED grid, 1 = chunky retro matrix
  waveform: boolean;
  glitchDegradation: boolean;
}

export type PillBotHudKind = 'clock' | 'status' | 'metric' | 'timer' | 'checkpoint';

export interface PillBotHudOverlay {
  id: number;
  kind: PillBotHudKind;
  title?: string;
  value: string;
  unit?: string;
  detail?: string;
  accent?: [number, number, number];
  startedAt: number;    // performance.now() timestamp in ms
  durationMs: number;   // total fade-in + hold + fade-out duration (default 5200)
}

export interface PillBotRuntimeState {
  t: number;
  nowMs?: number;
  isLight: boolean;
  degraded?: boolean;          // elevated memory pressure / slow local inference
  offline?: boolean;           // Gateway disconnected / reconnecting
  hud?: PillBotHudOverlay | null;
  framing?: PillBotFramingMode; // optional live UI framing override ('auto' | 'full' | 'close')
  depthZ?: number;             // spring-smoothed Z-depth in [-0.35 (stepped back) .. +0.48 (playful lean-in to glass)]
  pointerNear?: boolean;       // user cursor playfully near the glass -> subtle lean-in
}

/**
 * Compute target Z-depth in simulated 3D perspective space:
 *  - Negative (-0.24..0): stepped comfortably back in the depth field (full body visible)
 *  - Zero (0.0): balanced general-use full-body presence
 *  - Positive (+0.28..+0.45): playful lean-in up close to the user's glass!
 */
export function computeTargetDepthZ(
  frame: AvatarRigFrame,
  framing: PillBotFramingMode = 'auto',
  pointerNear = false,
): number {
  if (framing === 'full') return -0.12;
  if (framing === 'close') return 0.32;

  // Dynamic 'auto' living perspective: sweet-spot full-body presence (~68-72% stage height) with playful lean-ins
  const emotion = frame.emotion || 'neutral';
  const au2 = frame.affect?.au.au2OuterBrowUp ?? 0;
  let z = 0.0;

  // Playful lean-in toward the screen on joy, greeting eyebrow-flash, surprise, excitement, or cursor curiosity
  if (emotion === 'joy' || emotion === 'excited' || emotion === 'love' || emotion === 'laughing') {
    z += 0.24;
  } else if (emotion === 'surprised' || au2 > 0.28) {
    z += 0.20;
  } else if (frame.mode === 'thinking' || emotion === 'thinking' || frame.affect?.objective === 'deliberate') {
    z -= 0.14; // thoughtful slight step-back while contemplating
  } else if (emotion === 'sleepy') {
    z -= 0.12;
  }

  // Forward lean from spring Rig gestures or playful pointer proximity
  z += clamp(frame.lean || 0, -0.35, 0.45) * 0.36;
  if (pointerNear) z += 0.14;

  return clamp(z, -0.28, 0.36);
}

/** Smooth cubic ease-in-out fade envelope for temporary LED body HUD overlays. */
export function computeHudEnvelope(
  elapsedMs: number,
  durationMs = 5200,
): { active: boolean; alpha: number; progress: number } {
  const dur = Math.max(1200, Number.isFinite(durationMs) ? durationMs : 5200);
  if (!Number.isFinite(elapsedMs) || elapsedMs < 0 || elapsedMs >= dur) {
    return { active: false, alpha: 0, progress: elapsedMs >= dur ? 1 : 0 };
  }
  const fadeIn = Math.min(620, dur * 0.2);
  const fadeOut = Math.min(860, dur * 0.26);
  let alpha = 1;
  if (elapsedMs < fadeIn) {
    const u = elapsedMs / fadeIn;
    alpha = 1 - (1 - u) ** 3;
  } else if (elapsedMs > dur - fadeOut) {
    const u = (dur - elapsedMs) / fadeOut;
    alpha = 1 - (1 - u) ** 3;
  }
  return { active: true, alpha: clamp(alpha, 0, 1), progress: clamp(elapsedMs / dur, 0, 1) };
}

/** Build a live local digital clock HUD overlay payload from the host system clock. */
export function createLocalClockHud(id: number, durationMs = 5200, now: Date = new Date()): PillBotHudOverlay {
  const hours24 = now.getHours();
  const h12 = hours24 % 12 || 12;
  const mins = String(now.getMinutes()).padStart(2, '0');
  const unit = hours24 >= 12 ? 'PM' : 'AM';
  const datePart = now.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const tzMatch = now.toLocaleTimeString(undefined, { timeZoneName: 'short' }).match(/([A-Z]{2,5})$/);
  const tz = tzMatch ? ` · ${tzMatch[1]}` : '';
  return {
    id,
    kind: 'clock',
    title: 'LOCAL TIME',
    value: `${h12}:${mins}`,
    unit,
    detail: `${datePart}${tz}`,
    startedAt: typeof performance !== 'undefined' ? performance.now() : Date.now(),
    durationMs,
  };
}

export type PillBotExpression =
  | 'neutral'
  | 'default_smile'
  | 'smile'
  | 'joy'
  | 'bored'
  | 'nonplussed'
  | 'ping'
  | 'empathy'
  | 'talk_smile'
  | 'talk_down'
  | 'talk_block';

function parseRgb(val: unknown, fallback: [number, number, number]): [number, number, number] {
  if (Array.isArray(val) && val.length >= 3 && val.every(x => typeof x === 'number' && Number.isFinite(x))) {
    return [clamp(val[0], 0, 255), clamp(val[1], 0, 255), clamp(val[2], 0, 255)];
  }
  return fallback;
}

function rgba(c: [number, number, number], a = 1): string {
  return `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${clamp(a)})`;
}

/** Resolve built-in defaults merged with any user ~/.jaeger/look.json style overrides. */
export function resolvePillBotTheme(style?: Record<string, unknown> | null): PillBotTheme {
  const s = style || {};
  const rawMode = String(s.shell_mode ?? s.shellMode ?? 'auto').toLowerCase();
  const shellMode: ShellMode =
    rawMode === 'ceramic' || rawMode === 'pearl' || rawMode === 'obsidian' ? rawMode : 'auto';
  const rawFraming = String(s.framing ?? 'auto').toLowerCase();
  const framing: PillBotFramingMode =
    rawFraming === 'full' || rawFraming === 'close' ? rawFraming : 'auto';
  const accent = parseRgb(s.tint ?? s.accent_color ?? s.accentColor, [95, 224, 208]);
  const secondary = parseRgb(s.accent ?? s.secondary_accent, [129, 140, 248]);
  const shellColor = Array.isArray(s.shell_color ?? s.shellColor)
    ? parseRgb(s.shell_color ?? s.shellColor, [238, 246, 255])
    : undefined;
  const eyeColor = Array.isArray(s.eye_color ?? s.eyeColor)
    ? parseRgb(s.eye_color ?? s.eyeColor, [14, 22, 34])
    : undefined;

  return {
    shellMode,
    framing,
    shellColor,
    eyeColor,
    accentColor: accent,
    secondaryAccent: secondary,
    pixelDensity: clamp(Number(s.pixel_density ?? s.pixelDensity ?? 0.35), 0, 1),
    waveform: s.waveform !== false,
    glitchDegradation: s.glitch_degradation !== false && s.glitchDegradation !== false,
  };
}

/** Determine the cleanest minimalist expression archetype from live Rig + AffectEngine + speech state. */
export function classifyPillBotExpression(frame: AvatarRigFrame): PillBotExpression {
  const affect = frame.affect;
  const valence = affect?.valence ?? frame.smile * 0.6;
  const au2 = affect?.au.au2OuterBrowUp ?? 0;
  const au5 = affect?.au.au5UpperLidUp ?? 0;
  const emotion = frame.emotion || 'neutral';
  const speechOpen = Math.max(
    frame.jaw || 0,
    frame.lipAA || 0,
    frame.lipOH || 0,
    frame.lipOU || 0,
    frame.lipEE || 0,
    frame.lipIH || 0,
  );

  if (speechOpen > 0.14) {
    if (valence < -0.15 || emotion === 'sad' || emotion === 'angry') return 'talk_down';
    if ((frame.lipOH || 0) + (frame.lipOU || 0) > (frame.lipAA || 0) + (frame.lipEE || 0) + 0.12) return 'talk_block';
    return 'talk_smile';
  }
  if (emotion === 'surprised' || emotion === 'scared' || au2 > 0.34 || au5 > 0.42) return 'ping';
  if (emotion === 'joy' || emotion === 'laughing' || emotion === 'excited') return 'joy';
  if (emotion === 'sleepy') return 'bored';
  if (emotion === 'confused' || emotion === 'thinking' || affect?.objective === 'deliberate') return 'nonplussed';
  if (emotion === 'sad' || emotion === 'angry' || affect?.objective === 'empathize' || affect?.objective === 'co_regulate') {
    return 'empathy';
  }
  if (valence > 0.35 || emotion === 'love') return 'smile';
  if (valence > 0.08) return 'default_smile';
  return 'neutral';
}

/** Compute effective pixel block size (0 = smooth vector, 4..18 = subtle micro-LED -> chunky degraded pixels). */
export function computePixelGridStep(
  theme: PillBotTheme,
  frame: AvatarRigFrame,
  state: PillBotRuntimeState,
): { stepPx: number; glitchActive: boolean; glitchShift: number } {
  const baseStep = theme.pixelDensity > 0.05 ? Math.round(mix(3, 14, theme.pixelDensity)) : 0;
  if (!theme.glitchDegradation) {
    return { stepPx: baseStep, glitchActive: false, glitchShift: 0 };
  }
  const thinking = frame.mode === 'thinking';
  const degraded = Boolean(state.degraded);
  const offline = Boolean(state.offline);

  // Subtle deterministic glitch-blink window: ~130 ms pulse every ~5.5 s when thinking/degraded, faster when offline.
  const period = offline ? 2.4 : degraded ? 4.2 : thinking ? 6.4 : 0;
  const phase = period > 0 ? state.t % period : 99;
  const glitchActive = period > 0 && phase < 0.15;
  const glitchShift = glitchActive ? Math.sin(state.t * 95) * (offline ? 14 : 8) : 0;

  let extra = 0;
  if (offline) extra = 10;
  else if (degraded) extra = 5;
  else if (glitchActive) extra = 6;
  return { stepPx: Math.min(20, baseStep + extra), glitchActive, glitchShift };
}

/** Draw a shape onto an optional pixelated micro-LED offscreen buffer so eyes & mouth share authentic pixel quantization. */
let faceBuffer: HTMLCanvasElement | OffscreenCanvas | null = null;

function ensureFaceBuffer(size: number): HTMLCanvasElement | OffscreenCanvas {
  if (!faceBuffer) {
    faceBuffer = typeof document !== 'undefined' ? document.createElement('canvas') : new OffscreenCanvas(size, size);
  }
  if (faceBuffer.width !== size || faceBuffer.height !== size) {
    faceBuffer.width = size;
    faceBuffer.height = size;
  }
  return faceBuffer;
}

/**
 * Paint the complete Pill-Bot / Translator avatar onto a 1024x1024 Canvas2D context.
 * Returns the live accent RGB triplet so shared drawFx particles harmonize with the shell.
 */
export function paintPillBot(
  ctx: CanvasRenderingContext2D,
  frame: AvatarRigFrame,
  theme: PillBotTheme,
  state: PillBotRuntimeState,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const aspect = H > 0 ? W / H : 1;
  const isWideStage = aspect > 1.35;
  const kBase = Math.min(W, H) / 1024;
  const t = state.t;

  // Simulated 3D perspective camera depth (spring-smoothed in Stage.tsx, or instant target fallback)
  const framingMode: PillBotFramingMode = state.framing ?? theme.framing ?? 'auto';
  const depthZ = clamp(
    state.depthZ !== undefined ? state.depthZ : computeTargetDepthZ(frame, framingMode, Boolean(state.pointerNear)),
    -0.35,
    0.48,
  );
  // Perspective projection scale: commanding sweet-spot presence (~68-72% stage height) at z=0, playfully close at z=+0.3
  const basePresence = isWideStage ? 1.14 : 1.02;
  const perspScale = basePresence / (1 - depthZ * 0.56);
  const k = kBase * perspScale;

  // 1. Resolve dark/light shell palette dynamically on every frame (instant Light/Dark mode auto-switching!)
  //    Light mode -> sculpted cool-white frosted ceramic; Dark mode -> smoked obsidian/slate with luminous rim glow.
  const effectiveShell: 'ceramic' | 'pearl' | 'obsidian' =
    theme.shellMode === 'auto' ? (state.isLight ? 'ceramic' : 'obsidian') : theme.shellMode;
  const isObsidian = effectiveShell === 'obsidian';

  // Blend character accent with live PAD tint from AffectEngine/Rig
  const rigRgb: [number, number, number] = [
    clamp(frame.tintR ?? 0.37) * 255,
    clamp(frame.tintG ?? 0.88) * 255,
    clamp(frame.tintB ?? 0.82) * 255,
  ];
  const accent: [number, number, number] = [
    mix(theme.accentColor[0], rigRgb[0], 0.32),
    mix(theme.accentColor[1], rigRgb[1], 0.32),
    mix(theme.accentColor[2], rigRgb[2], 0.32),
  ];
  const secondary = theme.secondaryAccent;
  const arousal = frame.affect?.arousal ?? 0.28;
  const valence = frame.affect?.valence ?? 0.14;
  const au = frame.affect?.au;

  // 2. Ambient PAD-Affect 3D Depth Field (replaces flat #000 black)
  ctx.clearRect(0, 0, W, H);
  const maxDim = Math.max(W, H);
  const bg = ctx.createRadialGradient(W * 0.5, H * 0.44, maxDim * 0.04, W * 0.5, H * 0.5, maxDim * 0.72);
  if (state.isLight) {
    bg.addColorStop(0, `rgba(${Math.round(mix(244, accent[0], 0.14))},${Math.round(mix(248, accent[1], 0.14))},${Math.round(mix(254, accent[2], 0.14))},1)`);
    bg.addColorStop(0.55, '#e8eef6');
    bg.addColorStop(1, '#dce4ef');
  } else {
    bg.addColorStop(0, rgba(accent, 0.14 + arousal * 0.08 + Math.max(0, depthZ) * 0.08));
    bg.addColorStop(0.45, '#0b121e');
    bg.addColorStop(1, '#05080f');
  }
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  // Subtle 3D perspective studio floor glow so you feel Pill-Bot stepping back & forth in real space
  const floorY = H * (isWideStage ? 0.84 : 0.76);
  const floorGlow = ctx.createRadialGradient(W * 0.5, floorY, maxDim * 0.02, W * 0.5, floorY, maxDim * 0.42);
  floorGlow.addColorStop(0, rgba(accent, state.isLight ? 0.09 : 0.11));
  floorGlow.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = floorGlow;
  ctx.fillRect(0, floorY - maxDim * 0.25, W, maxDim * 0.5);

  // Subtle breathing ambient halo behind the capsule (scales with depth proximity)
  const speakEnergy = clamp(Math.max(frame.jaw || 0, (frame.energy || 0) * 1.15));
  const haloR = (310 + (frame.breath || 0) * 10 + speakEnergy * 24) * k;
  const haloY = H * (isWideStage ? 0.45 : 0.44);
  const halo = ctx.createRadialGradient(W * 0.5, haloY, haloR * 0.18, W * 0.5, haloY, haloR * 1.24);
  halo.addColorStop(0, rgba(accent, (state.isLight ? 0.16 : 0.24) + speakEnergy * 0.14 + Math.max(0, depthZ) * 0.12));
  halo.addColorStop(0.6, rgba(secondary, state.isLight ? 0.06 : 0.08));
  halo.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = halo;
  ctx.fillRect(0, 0, W, H);

  // 3. Capsule / Pill-Bot 2.5D Transform (breathing, nod, openness head tilt, parallax & playful Z-depth glide)
  const yaw = clamp(frame.yaw || 0, -0.7, 0.7);
  const pitch = clamp(frame.pitch || 0, -0.55, 0.55);
  const hoverY = (frame.breath || 0) * 10 * k;
  const headDx = yaw * 26 * k;
  const depthOffsetY = depthZ * (isWideStage ? 64 : 44) * kBase; // playful lean-in peeks up close to the glass
  const headDy = (-pitch * 18 - (frame.lift || 0) * 12 + (frame.crouch || 0) * 14) * k + hoverY + depthOffsetY;
  const headRoll = clamp(frame.roll || 0, -0.45, 0.45) * 0.24;

  const cx = W * 0.5 + headDx;
  const cy = H * (isWideStage ? 0.45 : 0.43) + headDy;
  const shellW = 396 * k;
  const shellH = 496 * k; // slightly taller sculpted capsule body so stepping back reveals more of its silhouette
  const shellR = shellW * 0.5;

  // Soft studio ground shadow underneath the floating capsule (shrinks when stepping back, softens when leaning close)
  ctx.save();
  const shadowY = Math.min(H * 0.92, cy + shellH * 0.56);
  const shadowScale = clamp(1 - depthZ * 0.35, 0.6, 1.25);
  const shadowAlpha = clamp((state.isLight ? 0.18 : 0.50) * (1 - Math.max(0, depthZ) * 0.55), 0.06, 0.52);
  const shadowX = cx - yaw * 14 * k;
  const shadowGrad = ctx.createRadialGradient(shadowX, shadowY, 10 * k, shadowX, shadowY, shellW * 0.54 * shadowScale);
  shadowGrad.addColorStop(0, state.isLight ? `rgba(30,45,68,${shadowAlpha})` : `rgba(0,0,0,${shadowAlpha})`);
  shadowGrad.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = shadowGrad;
  ctx.beginPath();
  ctx.ellipse(shadowX, shadowY, shellW * 0.52 * shadowScale, 30 * k * shadowScale, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // 4. Sculpted 3D Capsule Shell
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(headRoll);

  const drawShellPath = (inset = 0) => {
    const w = shellW - inset * 2;
    const h = shellH - inset * 2;
    const r = Math.min(w * 0.5, shellR - inset);
    ctx.beginPath();
    ctx.roundRect(-w / 2, -h / 2, w, h, [r, r, r * 0.88, r * 0.88]);
  };

  // Outer rim glow (subtle luminous edge in dark mode, clean ceramic definition in light mode)
  ctx.save();
  drawShellPath(0);
  ctx.shadowColor = rgba(accent, state.isLight ? 0.22 : 0.46 + speakEnergy * 0.24);
  ctx.shadowBlur = (state.isLight ? 24 : 38 + speakEnergy * 18) * k;

  // Spherical 3D shading gradient (light source slightly upper-left, matching Reference Images 2 & 3)
  const shellGrad = ctx.createRadialGradient(
    -shellW * 0.16,
    -shellH * 0.24,
    shellW * 0.06,
    0,
    shellH * 0.06,
    shellH * 0.78,
  );
  if (isObsidian) {
    const base = theme.shellColor ?? [32, 42, 58];
    shellGrad.addColorStop(0, rgba([mix(base[0], 110, 0.45), mix(base[1], 130, 0.45), mix(base[2], 155, 0.45)], 0.98));
    shellGrad.addColorStop(0.55, rgba(base, 0.98));
    shellGrad.addColorStop(1, 'rgba(10,14,22,1)');
  } else if (effectiveShell === 'ceramic') {
    const base = theme.shellColor ?? [246, 250, 255];
    shellGrad.addColorStop(0, '#ffffff');
    shellGrad.addColorStop(0.52, rgba(base, 1));
    shellGrad.addColorStop(0.84, '#cdd9e6');
    shellGrad.addColorStop(1, '#aebfcc');
  } else {
    // Luminous frosted pearl-glass shell (pops beautifully on dark mode!)
    const base = theme.shellColor ?? [234, 245, 255];
    shellGrad.addColorStop(0, '#f8fcff');
    shellGrad.addColorStop(0.45, rgba(base, 0.98));
    shellGrad.addColorStop(0.8, `rgba(${Math.round(mix(165, accent[0], 0.22))},${Math.round(mix(192, accent[1], 0.22))},${Math.round(mix(218, accent[2], 0.22))},0.97)`);
    shellGrad.addColorStop(1, `rgba(${Math.round(mix(96, accent[0], 0.25))},${Math.round(mix(124, accent[1], 0.25))},${Math.round(mix(154, accent[2], 0.25))},0.98)`);
  }
  ctx.fillStyle = shellGrad;
  ctx.fill();
  ctx.restore();

  // Clip interior features strictly inside the capsule shell
  ctx.save();
  drawShellPath(6 * k);
  ctx.clip();

  // Subtle frosted inner ambient reflection along lower rim & side edges
  const rimGrad = ctx.createLinearGradient(0, -shellH * 0.5, 0, shellH * 0.5);
  rimGrad.addColorStop(0, isObsidian ? 'rgba(255,255,255,0.10)' : 'rgba(255,255,255,0.42)');
  rimGrad.addColorStop(0.35, 'rgba(255,255,255,0)');
  rimGrad.addColorStop(0.85, rgba(accent, isObsidian ? 0.14 : 0.12));
  rimGrad.addColorStop(1, rgba(accent, isObsidian ? 0.26 : 0.22));
  ctx.fillStyle = rimGrad;
  ctx.fillRect(-shellW / 2, -shellH / 2, shellW, shellH);

  // Subtle curved top glass highlight crescent (glides across the 3D dome with yaw/pitch & brightens when leaning close)
  ctx.save();
  const specAlpha = (isObsidian ? 0.08 : 0.52) + Math.max(0, depthZ) * (isObsidian ? 0.06 : 0.12);
  ctx.fillStyle = `rgba(255,255,255,${clamp(specAlpha, 0.04, 0.72)})`;
  ctx.beginPath();
  ctx.ellipse(
    -shellW * 0.14 - yaw * 28 * k,
    -shellH * 0.34 + pitch * 14 * k,
    shellW * 0.24,
    shellH * 0.062,
    -0.22 + yaw * 0.18,
    0,
    Math.PI * 2,
  );
  ctx.fill();
  ctx.restore();

  // Subtle fine holographic scan-grid inside the face display area (adds tactile depth like Image 3)
  if (theme.pixelDensity > 0.1) {
    ctx.save();
    ctx.strokeStyle = isObsidian ? rgba(accent, 0.05) : 'rgba(20,40,68,0.035)';
    ctx.lineWidth = 1;
    const grid = Math.max(8, Math.round(14 * k));
    ctx.beginPath();
    for (let x = -shellW / 2; x <= shellW / 2; x += grid) {
      ctx.moveTo(x, -shellH / 2);
      ctx.lineTo(x, shellH / 2);
    }
    for (let y = -shellH / 2; y <= shellH / 2; y += grid) {
      ctx.moveTo(-shellW / 2, y);
      ctx.lineTo(shellW / 2, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  // 5. Minimalist Expressive Face (Eyes + Mouth) with Optional Pixel Quantization & Glitch-Blinks
  const expr = classifyPillBotExpression(frame);
  const { stepPx, glitchActive, glitchShift } = computePixelGridStep(theme, frame, state);
  const featureColor = isObsidian
    ? rgba(theme.eyeColor ?? accent, 0.96)
    : rgba(theme.eyeColor ?? [14, 22, 34], 0.94);

  // 2.5D cylindrical face shift: combines gaze + head yaw/pitch so features wrap naturally around the curved shell
  const faceTurnX = clamp((frame.gazeX || 0) * 0.65 + yaw * 0.65, -1, 1);
  const faceTurnY = clamp(-(frame.gazeY || 0) * 0.65 - pitch * 0.55, -1, 1);
  const gazeX = faceTurnX * 38 * k;
  const gazeY = faceTurnY * 24 * k;
  const faceCenterX = gazeX;
  const faceCenterY = -36 * k + gazeY;

  const paintFeatures = (fctx: CanvasRenderingContext2D, scale: number, ox: number, oy: number) => {
    fctx.save();
    fctx.translate(ox, oy);
    fctx.scale(scale, scale);
    fctx.fillStyle = featureColor;
    fctx.strokeStyle = featureColor;
    fctx.lineCap = 'round';
    fctx.lineJoin = 'round';
    if (isObsidian) {
      fctx.shadowColor = rgba(accent, 0.55);
      fctx.shadowBlur = 10;
    }

    // ── Vertical Pill Eyes ──
    const eyeSpread = 86;
    const eyeBaseW = expr === 'ping' ? 20 : 25;
    const eyeBaseH = expr === 'ping' ? 68 : expr === 'bored' ? 8 : 54;
    const duchenneLift = clamp(au?.au6CheekRaise ?? frame.low ?? 0, 0, 1);
    const browFlashBoost = clamp((au?.au2OuterBrowUp ?? 0) * 14, 0, 14);
    const blinkL = clamp(frame.blinkL || 0);
    const blinkR = clamp(frame.blinkR || 0);

    if (glitchActive) {
      // Crisp horizontal scanline glitch-blink (inspired by Reference Image 2 bottom row!)
      const bars: Array<[number, number, number, number]> = [
        [-eyeSpread - 18 + glitchShift * 0.4, -4, 42, 9],
        [-28 - glitchShift * 0.6, 2, 56, 8],
        [eyeSpread - 24 + glitchShift * 0.5, -6, 44, 9],
        [-eyeSpread + 12, -14, 18, 7],
        [eyeSpread - 10, 8, 16, 7],
      ];
      for (const [bx, by, bw, bh] of bars) {
        fctx.fillRect(bx, by, bw, bh);
      }
    } else {
      for (const side of [-1, 1] as const) {
        const blink = side < 0 ? blinkL : blinkR;
        // 2.5D cylindrical foreshortening: far eye narrows & pulls inward slightly on head turn
        const foreshorten = 1 - Math.abs(faceTurnX) * 0.10;
        const depthBias = 1 + side * faceTurnX * 0.11;
        const ex = side * eyeSpread * foreshorten;
        // Subtle eyebrow-flash vertical rise & asymmetric curiosity
        const asym = clamp(((frame.browR || 0) - (frame.browL || 0)) * side * 5, -6, 6);
        const rawH = (eyeBaseH + browFlashBoost + asym) * (1 - blink * 0.9) * (0.96 + 0.04 * depthBias);
        const eh = Math.max(5, rawH);
        const ew = eyeBaseW * (1 + blink * 0.22) * depthBias;
        const ey = -12 - browFlashBoost * 0.25 + side * faceTurnX * faceTurnY * 4;
        const radius = Math.min(ew * 0.48, eh * 0.48);

        fctx.beginPath();
        fctx.roundRect(ex - ew / 2, ey - eh / 2, ew, eh, radius);
        fctx.fill();

        // Ekman AU6 Duchenne authenticity: genuine warmth gently curves the lower eye edge upward!
        if (duchenneLift > 0.22 && blink < 0.45 && expr !== 'bored' && expr !== 'ping') {
          fctx.save();
          fctx.globalCompositeOperation = 'destination-out';
          fctx.beginPath();
          fctx.ellipse(ex, ey + eh * 0.62, ew * 0.72, eh * 0.28 * duchenneLift, 0, 0, Math.PI * 2);
          fctx.fill();
          fctx.restore();
        }
      }
    }

    // ── Expressive Minimalist Line / D-Mouth + Kokoro 5-Vowel Sync ──
    const vObj = { aa: frame.lipAA, ee: frame.lipEE, ih: frame.lipIH, oh: frame.lipOH, ou: frame.lipOU };
    const ms = mouthShape(vObj, frame.jaw || 0);
    const my = 18 + (expr === 'nonplussed' ? -2 : 0);
    const mx = expr === 'nonplussed' ? 10 : clamp(frame.mouthX || 0, -0.6, 0.6) * 14;
    const lw = 10.5;
    fctx.lineWidth = lw;

    if (expr === 'talk_smile' || expr === 'talk_down' || expr === 'talk_block') {
      const open = clamp(ms.open, 0.12, 1);
      const mw = clamp(32 * ms.width, 20, 56);
      const mh = 8 + open * 36 * (1 - 0.3 * ms.flat);
      if (expr === 'talk_block') {
        // Rounded pill / O-block mouth for oh / ou
        fctx.beginPath();
        fctx.roundRect(mx - mw * 0.44, my - mh * 0.35, mw * 0.88, Math.max(10, mh * 0.86), Math.min(mw * 0.32, mh * 0.38));
        fctx.fill();
      } else if (expr === 'talk_down') {
        // Empathetic downward open dome (`DOWN TALK`)
        fctx.beginPath();
        fctx.moveTo(mx - mw * 0.65, my + mh * 0.38);
        fctx.quadraticCurveTo(mx, my - mh * 0.75, mx + mw * 0.65, my + mh * 0.38);
        fctx.closePath();
        fctx.fill();
      } else {
        // Warm D-mouth (`SMILE TALK`)
        fctx.beginPath();
        fctx.moveTo(mx - mw * 0.68, my - 3);
        fctx.lineTo(mx + mw * 0.68, my - 3);
        fctx.quadraticCurveTo(mx + mw * 0.52, my + mh, mx, my + mh);
        fctx.quadraticCurveTo(mx - mw * 0.52, my + mh, mx - mw * 0.68, my - 3);
        fctx.closePath();
        fctx.fill();
      }
    } else if (expr === 'joy') {
      // Classic filled D-smile (`JOY` from Reference Image 2!)
      const mw = 40;
      const mh = 34;
      fctx.beginPath();
      fctx.moveTo(mx - mw, my - 4);
      fctx.lineTo(mx + mw, my - 4);
      fctx.quadraticCurveTo(mx + mw * 0.82, my + mh, mx, my + mh);
      fctx.quadraticCurveTo(mx - mw * 0.82, my + mh, mx - mw, my - 4);
      fctx.closePath();
      fctx.fill();
    } else if (expr === 'smile' || expr === 'default_smile') {
      // Charming soft rounded u-smile (`SMILE` / `DEFAULT SMILE`)
      const mw = expr === 'smile' ? 32 : 22;
      const dip = expr === 'smile' ? 18 : 13;
      fctx.beginPath();
      fctx.moveTo(mx - mw, my - 2);
      fctx.quadraticCurveTo(mx - mw * 0.55, my + dip, mx, my + dip);
      fctx.quadraticCurveTo(mx + mw * 0.55, my + dip, mx + mw, my - 2);
      fctx.stroke();
    } else if (expr === 'empathy') {
      // Subtle caring downward arc
      const mw = 26;
      fctx.beginPath();
      fctx.moveTo(mx - mw, my + 8);
      fctx.quadraticCurveTo(mx, my - 6, mx + mw, my + 8);
      fctx.stroke();
    } else if (expr === 'nonplussed') {
      // Short offset line (`NON PLUSSED`)
      fctx.beginPath();
      fctx.moveTo(mx - 12, my);
      fctx.lineTo(mx + 12, my);
      fctx.stroke();
    } else if (expr === 'ping') {
      // Alert crisp short dash (`PING!`)
      fctx.beginPath();
      fctx.moveTo(mx - 14, my - 2);
      fctx.lineTo(mx + 14, my - 2);
      fctx.stroke();
    } else {
      // `neutral` or `bored`: clean centered minimalist bar
      const mw = expr === 'bored' ? 32 : 26;
      fctx.beginPath();
      fctx.moveTo(mx - mw, my);
      fctx.lineTo(mx + mw, my);
      fctx.stroke();
    }

    fctx.restore();
  };

  const hudNow = state.nowMs ?? (typeof performance !== 'undefined' ? performance.now() : t * 1000);
  const hudEnv = state.hud ? computeHudEnvelope(hudNow - state.hud.startedAt, state.hud.durationMs) : { active: false, alpha: 0, progress: 0 };
  const faceVisibility = hudEnv.active ? clamp(1 - hudEnv.alpha * 0.88, 0.12, 1) : 1;

  // Render face either directly (crisp vector) or quantized through a low-res offscreen pixel grid
  ctx.save();
  ctx.globalAlpha = faceVisibility;
  if (stepPx >= 3) {
    const bufRes = Math.max(24, Math.round(360 / Math.max(1, stepPx * 0.55)));
    const buf = ensureFaceBuffer(bufRes);
    const bctx = buf.getContext('2d') as CanvasRenderingContext2D | null;
    if (bctx) {
      bctx.clearRect(0, 0, bufRes, bufRes);
      paintFeatures(bctx, bufRes / 360, bufRes / 2, bufRes / 2);
      ctx.save();
      ctx.imageSmoothingEnabled = false;
      const drawSize = 360 * k;
      ctx.drawImage(buf as CanvasImageSource, faceCenterX - drawSize / 2, faceCenterY - drawSize / 2, drawSize, drawSize);
      ctx.restore();
    }
  } else {
    paintFeatures(ctx, k, faceCenterX, faceCenterY);
  }
  ctx.restore();

  // 5b. Extensible Pill-Bot LED Body HUD Overlay (clock, status, metric, timer, checkpoint)
  if (state.hud && hudEnv.active && hudEnv.alpha > 0.005) {
    const hud = state.hud;
    const a = hudEnv.alpha;
    const hudCol: [number, number, number] = hud.accent ?? (isObsidian ? accent : state.isLight ? [22, 48, 84] : accent);
    const ledInk = isObsidian ? [232, 250, 255] as [number, number, number] : state.isLight ? [15, 29, 48] as [number, number, number] : [18, 36, 56] as [number, number, number];
    const glowCol = isObsidian ? hudCol : state.isLight ? [45, 118, 210] as [number, number, number] : hudCol;

    ctx.save();
    ctx.globalAlpha = a;

    // Subtle frosted LED display wash & micro-scanlines inside the curved capsule shell
    const wash = ctx.createRadialGradient(0, -14 * k, 12 * k, 0, -14 * k, shellW * 0.58);
    wash.addColorStop(0, rgba(glowCol, isObsidian ? 0.22 : 0.14));
    wash.addColorStop(1, rgba(glowCol, 0));
    ctx.fillStyle = wash;
    ctx.fillRect(-shellW * 0.52, -shellH * 0.52, shellW * 1.04, shellH * 1.04);

    // Delicate LED dot-matrix scanlines across the active display zone
    ctx.fillStyle = rgba(glowCol, isObsidian ? 0.09 : 0.06);
    for (let sy = -shellH * 0.24; sy <= shellH * 0.22; sy += 9 * k) {
      ctx.fillRect(-shellW * 0.44, sy, shellW * 0.88, 1.5 * k);
    }

    const slideY = (1 - a) * 14 * k;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    // Top eyebrow label (e.g. "LOCAL TIME", "CHECKPOINT", "STATUS")
    if (hud.title) {
      ctx.font = `700 ${Math.round(18 * k)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
      ctx.fillStyle = rgba(glowCol, isObsidian ? 0.92 : 0.86);
      ctx.shadowColor = rgba(glowCol, 0.55);
      ctx.shadowBlur = 10 * k;
      ctx.fillText(hud.title.toUpperCase(), 0, -76 * k + slideY);
    }

    // Primary LED readout (auto-sized for crispness; gently pulsing colon on clock)
    const rawVal = hud.value || '';
    const displayVal = hud.kind === 'clock' && Math.floor(t * 2) % 2 === 1
      ? rawVal.replace(':', ' ')
      : rawVal;
    const baseFontPx = rawVal.length <= 5 ? 88 : rawVal.length <= 8 ? 64 : rawVal.length <= 13 ? 46 : 34;
    const unitPx = Math.round(baseFontPx * 0.34);

    ctx.shadowColor = rgba(glowCol, isObsidian ? 0.85 : 0.42);
    ctx.shadowBlur = (isObsidian ? 22 : 12) * k;
    ctx.fillStyle = rgba(ledInk, 0.98);
    ctx.font = `700 ${Math.round(baseFontPx * k)}px ui-monospace, SFMono-Regular, Menlo, monospace`;

    if (hud.unit) {
      const valMetrics = ctx.measureText(rawVal);
      ctx.font = `700 ${Math.round(unitPx * k)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
      const unitMetrics = ctx.measureText(hud.unit);
      const gap = 8 * k;
      const totalW = valMetrics.width + gap + unitMetrics.width;
      const valX = -totalW / 2 + valMetrics.width / 2;
      const unitX = totalW / 2 - unitMetrics.width / 2;

      ctx.font = `700 ${Math.round(baseFontPx * k)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
      ctx.fillText(displayVal, valX, -8 * k + slideY);
      ctx.font = `700 ${Math.round(unitPx * k)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
      ctx.fillStyle = rgba(glowCol, 0.95);
      ctx.fillText(hud.unit, unitX, (baseFontPx * 0.14 - 8) * k + slideY);
    } else {
      ctx.fillText(displayVal, 0, -8 * k + slideY);
    }

    // Subtitle detail line (e.g. "Mon, Nov 30 · PST")
    if (hud.detail) {
      ctx.shadowBlur = 6 * k;
      ctx.font = `500 ${Math.round(21 * k)}px -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif`;
      ctx.fillStyle = rgba(ledInk, isObsidian ? 0.78 : 0.74);
      ctx.fillText(hud.detail, 0, 56 * k + slideY);
    }

    // Hairline LED fade-timer progress bar above the lower chin dot
    const barW = 148 * k;
    const barH = 3.5 * k;
    const barY = 92 * k + slideY;
    ctx.shadowBlur = 0;
    ctx.fillStyle = rgba(glowCol, 0.22);
    ctx.beginPath();
    ctx.roundRect(-barW / 2, barY, barW, barH, barH / 2);
    ctx.fill();
    const remainW = Math.max(0, barW * (1 - hudEnv.progress));
    if (remainW > 1) {
      ctx.fillStyle = rgba(glowCol, 0.88);
      ctx.shadowColor = rgba(glowCol, 0.65);
      ctx.shadowBlur = 8 * k;
      ctx.beginPath();
      ctx.roundRect(-barW / 2, barY, remainW, barH, barH / 2);
      ctx.fill();
    }

    ctx.restore();
  }

  // Minimal subtle micro-badge mark near lower capsule chin (tasteful Jenkins/Jaeger pulse dot)
  ctx.save();
  const pulseA = 0.28 + 0.25 * (0.5 + 0.5 * Math.sin(t * (frame.mode === 'thinking' ? 4.2 : 1.6))) + speakEnergy * 0.35 + hudEnv.alpha * 0.3;
  ctx.fillStyle = rgba(accent, pulseA);
  ctx.shadowColor = rgba(accent, 0.7);
  ctx.shadowBlur = 10 * k;
  ctx.beginPath();
  ctx.arc(0, shellH * 0.34, 5.5 * k, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ctx.restore(); // end shell clip

  // Crisp outer glass rim stroke
  ctx.save();
  drawShellPath(1 * k);
  ctx.strokeStyle = isObsidian
    ? rgba(accent, 0.52 + speakEnergy * 0.28 + hudEnv.alpha * 0.32)
    : state.isLight
      ? rgba(hudEnv.active ? [56, 130, 224] : [130, 152, 178], 0.42 + hudEnv.alpha * 0.34)
      : rgba(accent, 0.45 + speakEnergy * 0.3 + hudEnv.alpha * 0.32);
  ctx.lineWidth = (3.2 + hudEnv.alpha * 1.4) * k;
  ctx.stroke();
  ctx.restore();

  ctx.restore(); // end shell transform

  // 6. Live Dual-Layer Harmonic Translation Voice Wave underneath the Pill-Bot (responsive to any aspect ratio)
  if (theme.waveform) {
    const waveY = Math.min(H * 0.87, Math.max(H * 0.72, cy + shellH * 0.56));
    const waveW = Math.min(W * 0.74, 560 * kBase);
    const isThinking = frame.mode === 'thinking';
    const baseAmp = speakEnergy > 0.025 ? 0.14 + speakEnergy * 0.92 : isThinking ? 0.14 : 0.045;
    const vObj = { aa: frame.lipAA, ee: frame.lipEE, ih: frame.lipIH, oh: frame.lipOH, ou: frame.lipOU };
    const pts = waveLine(vObj, Math.max(frame.jaw || 0, baseAmp * 0.75), t, 76);

    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    // Secondary harmonic wave (synthetic signal layer — offset phase, softer secondary accent)
    ctx.beginPath();
    for (let i = 0; i < pts.length; i++) {
      const u = i / (pts.length - 1);
      const env = Math.sin(Math.PI * u) ** 1.6;
      const synthY = Math.sin(u * Math.PI * 6 - t * 6.5) * 0.55 * env * baseAmp * 54 * kBase;
      const x = W * 0.5 + (u - 0.5) * waveW;
      const y = waveY + synthY;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = rgba(secondary, (state.isLight ? 0.34 : 0.42) * (0.45 + speakEnergy * 0.55));
    ctx.lineWidth = 4.2 * kBase;
    ctx.shadowColor = rgba(secondary, 0.45);
    ctx.shadowBlur = 12 * kBase;
    ctx.stroke();

    // Primary translated voice wave (soft outer glow + crisp core)
    const layers: Array<[number, number, number]> = [
      [10 * kBase, 18 * kBase, state.isLight ? 0.24 : 0.34],
      [3.8 * kBase, 7 * kBase, state.isLight ? 0.88 : 0.96],
    ];
    for (const [lineW, blur, alpha] of layers) {
      ctx.beginPath();
      for (let i = 0; i < pts.length; i++) {
        const [nx, ny] = pts[i];
        const x = W * 0.5 + nx * waveW * 0.85;
        const y = waveY + ny * 60 * kBase;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = rgba(accent, alpha * (speakEnergy > 0.025 || isThinking ? 1 : 0.5));
      ctx.lineWidth = lineW;
      ctx.shadowColor = rgba(accent, 0.75);
      ctx.shadowBlur = blur;
      ctx.stroke();
    }
    ctx.restore();
  }

  return accent;
}
