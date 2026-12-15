// Native Canvas 2D interactive procedural renderers for upgraded avatar/v1 packs:
// - eve: glowing cyan/blue CRT phosphor eyes with expressive tilt + voice-reactive segmented mouth
// - hal_9000: photographic blue-steel camera lens bezel, wine-dark glass, crimson iris & hot core
// - halo: luminous mint-cyan core surrounded by a 48-bar reactive spectrum ring
// - orbs: 3D-projected dotted thought-orb constellation that shifts with mood, thinking, and speech
// - crazy_eyes: dual nested luminous concentric rings with counter-rotating crosshair iris & parallax
// - jp01 presets (matrix, emote, ring, tface, mochi_wave): delegated directly to ./jp01.js
//
// All renderers run on the exact same AvatarPerformanceDriver output (gaze, blinks, mood, breath,
// head tilt, 5-vowel lip-sync, and live audio amplitude) for 100% consistent responsiveness.

import { FACES } from './jp01.js';

export type ProceduralRendererId =
  | 'eve'
  | 'hal_9000'
  | 'halo'
  | 'orbs'
  | 'crazy_eyes'
  | 'jp01';

export interface ProceduralDriverFrame {
  mode?: string;
  emotion?: string;
  jaw?: number;
  energy?: number;
  lipAA?: number;
  lipEE?: number;
  lipIH?: number;
  lipOH?: number;
  lipOU?: number;
  gazeX?: number;
  gazeY?: number;
  blinkL?: number;
  blinkR?: number;
  browL?: number;
  browR?: number;
  tilt?: number;
  low?: number;
  yaw?: number;
  pitch?: number;
  roll?: number;
  breath?: number;
  lift?: number;
  crouch?: number;
  tintR?: number;
  tintG?: number;
  tintB?: number;
}

const clamp = (v: number, a = 0, b = 1) => Math.max(a, Math.min(b, Number.isFinite(v) ? v : a));
const lerp = (a: number, b: number, u: number) => a + (b - a) * u;

function mixRgb(a: [number, number, number], b: [number, number, number], u: number): [number, number, number] {
  const k = clamp(u);
  return [
    Math.round(lerp(a[0], b[0], k)),
    Math.round(lerp(a[1], b[1], k)),
    Math.round(lerp(a[2], b[2], k)),
  ];
}

function rgbStr(c: [number, number, number], alpha = 1): string {
  return `rgba(${c[0]},${c[1]},${c[2]},${clamp(alpha)})`;
}

export function resolveProceduralRenderer(style?: Record<string, unknown>): ProceduralRendererId | null {
  const raw = String(style?.renderer || '').trim().toLowerCase();
  if (raw === 'eve' || raw === 'hal_9000' || raw === 'halo' || raw === 'orbs' || raw === 'crazy_eyes' || raw === 'jp01') {
    return raw;
  }
  return null;
}

/** Paint EVE: broad glowing cyan/blue phosphor-scanline CRT eyes + voice-reactive segmented mouth. */
function paintEve(
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  t: number,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const S = Math.min(W, H);
  const cx = W * 0.5;
  const cy = H * 0.47;

  const emotion = out.emotion || 'neutral';
  const speak = clamp(Math.max(out.jaw || 0, (out.energy || 0) * 1.1));
  const gx = clamp(out.gazeX || 0, -1, 1);
  const gy = clamp(out.gazeY || 0, -1, 1);
  const breathY = (out.breath || 0) * S * 0.008;
  const headRoll = clamp(out.roll || 0, -0.35, 0.35) * 0.16;

  // Mood-driven eye tilt (EVE's primary expressive channel: inward = glare, outward = worry, curved = happy)
  let baseTilt = 0.04;
  let happyArc = 0;
  let squint = 0;
  let eyeTint: [number, number, number] = [90, 232, 255];
  let outerTint: [number, number, number] = [22, 118, 255];

  if (emotion === 'angry') {
    baseTilt = -0.34;
    squint = 0.35;
    eyeTint = [135, 220, 255];
    outerTint = [68, 110, 255];
  } else if (emotion === 'sad' || emotion === 'scared') {
    baseTilt = 0.28;
    squint = 0.18;
    eyeTint = [110, 200, 255];
  } else if (emotion === 'joy' || emotion === 'laughing' || emotion === 'excited' || emotion === 'love') {
    happyArc = emotion === 'laughing' ? 0.85 : 0.62;
    baseTilt = 0.06;
    eyeTint = emotion === 'love' ? [168, 232, 255] : [115, 245, 255];
  } else if (emotion === 'thinking' || emotion === 'confused' || emotion === 'smug') {
    squint = 0.24;
    baseTilt = emotion === 'smug' ? -0.14 : 0.1;
  } else if (emotion === 'surprised') {
    baseTilt = 0.0;
    squint = -0.14;
  } else if (emotion === 'sleepy') {
    squint = 0.68;
  }

  // Deep visor backdrop with subtle cyan CRT ambient bloom
  ctx.clearRect(0, 0, W, H);
  const bg = ctx.createRadialGradient(cx + gx * S * 0.06, cy, S * 0.04, cx, cy, S * 0.58);
  bg.addColorStop(0, `rgba(18, 66, 128, ${(0.24 + speak * 0.12).toFixed(3)})`);
  bg.addColorStop(0.55, 'rgba(5, 14, 28, 0.92)');
  bg.addColorStop(1, 'rgba(2, 4, 10, 1)');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  ctx.save();
  ctx.translate(cx + gx * S * 0.045, cy + breathY - gy * S * 0.032);
  ctx.rotate(headRoll);

  const eyeSpread = S * 0.185;
  const eyeRx = S * 0.132 * (1 + speak * 0.025);
  const eyeRyBase = S * 0.095;

  for (const side of [-1, 1] as const) {
    const blink = clamp(side < 0 ? (out.blinkL || 0) : (out.blinkR || 0));
    const open = clamp((1 - blink) * (1 - squint * 0.55), 0.05, 1.18);
    const ry = Math.max(S * 0.008, eyeRyBase * open);
    const asymTilt = emotion === 'thinking' || emotion === 'confused' ? side * 0.12 : 0;
    const angle = side * (baseTilt + clamp(out.tilt || 0, -0.4, 0.4) * 0.35) + asymTilt;

    ctx.save();
    ctx.translate(side * eyeSpread, 0);
    ctx.rotate(angle);

    // Outer phosphor glow
    ctx.save();
    ctx.shadowColor = rgbStr(outerTint, 0.9);
    ctx.shadowBlur = S * 0.065;
    ctx.fillStyle = rgbStr(outerTint, 0.45);
    ctx.beginPath();
    ctx.ellipse(0, 0, eyeRx * 1.04, ry * 1.05, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Main curved EVE eye path (superellipse-like soft lens, or happy upward crescent)
    ctx.save();
    ctx.beginPath();
    if (happyArc > 0.25 && blink < 0.5) {
      // Iconic WALL-E EVE happy curved eyes (arched top, smiling concave bottom)
      const w = eyeRx * 1.06;
      const topY = -ry * 0.92;
      const botY = ry * (0.58 - happyArc * 0.52);
      ctx.moveTo(-w, ry * 0.38);
      ctx.bezierCurveTo(-w * 0.72, topY * 1.15, w * 0.72, topY * 1.15, w, ry * 0.38);
      ctx.bezierCurveTo(w * 0.55, botY - ry * 0.55, -w * 0.55, botY - ry * 0.55, -w, ry * 0.38);
      ctx.closePath();
    } else {
      ctx.ellipse(0, 0, eyeRx, ry, 0, 0, Math.PI * 2);
    }

    const grad = ctx.createRadialGradient(
      gx * eyeRx * 0.18,
      -ry * 0.12 - gy * ry * 0.18,
      Math.max(2, S * 0.01),
      0,
      0,
      eyeRx * 1.12,
    );
    grad.addColorStop(0, '#ecffff');
    grad.addColorStop(0.32, rgbStr(eyeTint, 1));
    grad.addColorStop(0.76, rgbStr(outerTint, 0.96));
    grad.addColorStop(1, 'rgba(8, 52, 165, 0.88)');
    ctx.fillStyle = grad;
    ctx.fill();

    // Tightly packed horizontal CRT phosphor scanlines clipped inside the eye
    ctx.clip();
    const step = Math.max(3, Math.round(S * 0.0085));
    ctx.fillStyle = 'rgba(2, 10, 26, 0.34)';
    for (let y = -eyeRyBase * 1.4; y <= eyeRyBase * 1.4; y += step) {
      ctx.fillRect(-eyeRx * 1.3, y, eyeRx * 2.6, step * 0.38);
    }
    // Soft glossy inner glass shimmer
    ctx.fillStyle = 'rgba(255, 255, 255, 0.14)';
    ctx.beginPath();
    ctx.ellipse(-eyeRx * 0.18, -ry * 0.38, eyeRx * 0.55, Math.max(2, ry * 0.24), -0.08, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    ctx.restore();
  }

  // EVE's segmented voice-reactive phosphor mouth — completely dark at silence, lights up with speech
  if (speak > 0.035) {
    const segs = 9;
    const mouthY = S * 0.205;
    const totalW = S * 0.28;
    const gap = S * 0.009;
    const segW = (totalW - gap * (segs - 1)) / segs;
    const vowels = [
      out.lipOU || 0,
      out.lipOH || 0,
      out.lipAA || 0,
      out.lipEE || 0,
      out.lipIH || 0,
    ];
    ctx.save();
    ctx.shadowColor = rgbStr(eyeTint, 0.95);
    ctx.shadowBlur = S * 0.025;
    for (let i = 0; i < segs; i++) {
      const u = (i / (segs - 1)) * 2 - 1; // -1..1
      const env = Math.cos(u * Math.PI * 0.45);
      const vIdx = Math.min(vowels.length - 1, Math.floor((i / segs) * vowels.length));
      const wave = 0.55 + 0.45 * Math.sin(t * 16 + i * 0.95);
      const energy = clamp(speak * 0.72 + vowels[vIdx] * 0.55);
      const segH = Math.max(S * 0.008, S * 0.068 * env * energy * (0.68 + 0.32 * wave));
      const x = -totalW * 0.5 + i * (segW + gap);
      const curveY = happyArc > 0.2 ? -Math.abs(u) * S * 0.012 : (emotion === 'sad' ? Math.abs(u) * S * 0.012 : 0);
      const alpha = clamp(energy * 1.15, 0.18, 0.98);
      ctx.fillStyle = rgbStr(mixRgb(outerTint, eyeTint, 0.5 + 0.5 * env), alpha);
      ctx.beginPath();
      ctx.roundRect(x, mouthY + curveY - segH * 0.5, segW, segH, segW * 0.45);
      ctx.fill();
    }
    ctx.restore();
  }

  ctx.restore();
  return eyeTint;
}

/** Paint HAL 9000: metallic lens housing, wine-dark convex glass, crimson iris & voice-reactive hot core. */
function paintHal9000(
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  t: number,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const S = Math.min(W, H);
  const cx = W * 0.5;
  const cy = H * 0.5;

  const emotion = out.emotion || 'neutral';
  const speak = clamp(Math.max(out.jaw || 0, (out.energy || 0) * 1.25));
  const thinking = out.mode === 'thinking' || emotion === 'thinking';
  const alarmed = emotion === 'angry' || emotion === 'scared' || emotion === 'surprised';
  const gx = clamp(out.gazeX || 0, -1, 1);
  const gy = clamp(out.gazeY || 0, -1, 1);

  const pulseRate = alarmed ? 4.4 : thinking ? 2.4 : 0.85;
  const idlePulse = 0.5 + 0.5 * Math.sin(t * pulseRate * Math.PI);
  const intensity = clamp(
    0.72 + idlePulse * (alarmed ? 0.22 : thinking ? 0.14 : 0.06) + speak * 0.34,
    0.55,
    1.15,
  );

  // Dark instrument faceplate
  ctx.clearRect(0, 0, W, H);
  const plateGrad = ctx.createLinearGradient(0, 0, W, H);
  plateGrad.addColorStop(0, '#070a10');
  plateGrad.addColorStop(0.5, '#0e131d');
  plateGrad.addColorStop(1, '#04060a');
  ctx.fillStyle = plateGrad;
  ctx.fillRect(0, 0, W, H);

  // Subtle crimson room spill onto faceplate
  const spill = ctx.createRadialGradient(cx, cy, S * 0.08, cx, cy, S * 0.52);
  spill.addColorStop(0, `rgba(255, 24, 0, ${(0.24 * intensity).toFixed(3)})`);
  spill.addColorStop(0.65, `rgba(140, 8, 0, ${(0.1 * intensity).toFixed(3)})`);
  spill.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = spill;
  ctx.fillRect(0, 0, W, H);

  const R = S * 0.37;

  // Machined blue-steel outer metallic bezel
  const bezelGrad = ctx.createLinearGradient(cx - R, cy - R, cx + R, cy + R);
  bezelGrad.addColorStop(0, '#7896b8');
  bezelGrad.addColorStop(0.22, '#2a384a');
  bezelGrad.addColorStop(0.5, '#536d8a');
  bezelGrad.addColorStop(0.78, '#171f2b');
  bezelGrad.addColorStop(1, '#4c617a');
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.fillStyle = bezelGrad;
  ctx.fill();

  // Concentric matte black optical barrel rings
  for (const [frac, color] of [
    [0.91, '#0b0e14'],
    [0.86, '#1f2936'],
    [0.82, '#07090d'],
    [0.74, '#131720'],
  ] as const) {
    ctx.beginPath();
    ctx.arc(cx, cy, R * frac, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
  }

  // Deep wine-dark convex glass well
  const lensR = R * 0.72;
  const optX = cx + gx * lensR * 0.09;
  const optY = cy - gy * lensR * 0.09;
  const wellGrad = ctx.createRadialGradient(optX, optY, lensR * 0.02, cx, cy, lensR);
  wellGrad.addColorStop(0, '#3a0404');
  wellGrad.addColorStop(0.55, '#190204');
  wellGrad.addColorStop(0.88, '#0b0103');
  wellGrad.addColorStop(1, '#040103');
  ctx.beginPath();
  ctx.arc(cx, cy, lensR, 0, Math.PI * 2);
  ctx.fillStyle = wellGrad;
  ctx.fill();

  // Clip optics inside the convex glass well
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, lensR, 0, Math.PI * 2);
  ctx.clip();

  // Red iris annulus + bloom (voice & mood reactive)
  const irisR = lensR * (0.64 + speak * 0.16 + (alarmed ? 0.08 : 0));
  const irisGrad = ctx.createRadialGradient(optX, optY, lensR * 0.03, optX, optY, irisR);
  irisGrad.addColorStop(0, `rgba(255, 245, 200, ${clamp(0.95 * intensity)})`);
  irisGrad.addColorStop(0.14, `rgba(255, 198, 76, ${clamp(0.96 * intensity)})`);
  irisGrad.addColorStop(0.32, `rgba(255, 42, 0, ${clamp(0.92 * intensity)})`);
  irisGrad.addColorStop(0.62, `rgba(195, 10, 0, ${clamp(0.65 * intensity)})`);
  irisGrad.addColorStop(1, 'rgba(110, 0, 0, 0)');
  ctx.fillStyle = irisGrad;
  ctx.fillRect(cx - lensR, cy - lensR, lensR * 2, lensR * 2);

  // Subtle concentric internal glass aperture rings
  ctx.strokeStyle = `rgba(255, 68, 28, ${(0.22 + speak * 0.25).toFixed(3)})`;
  ctx.lineWidth = Math.max(1.5, S * 0.003);
  for (const ringFrac of [0.24, 0.42, 0.58]) {
    ctx.beginPath();
    ctx.arc(optX, optY, lensR * ringFrac * (1 + speak * 0.06), 0, Math.PI * 2);
    ctx.stroke();
  }

  // Hot yellow-white core pinpoint
  const coreR = lensR * (0.085 + speak * 0.045 + idlePulse * 0.01);
  const coreGrad = ctx.createRadialGradient(optX, optY, 0, optX, optY, coreR * 2.2);
  coreGrad.addColorStop(0, '#ffffff');
  coreGrad.addColorStop(0.35, '#ffe9a8');
  coreGrad.addColorStop(0.7, 'rgba(255, 92, 16, 0.65)');
  coreGrad.addColorStop(1, 'rgba(255, 34, 0, 0)');
  ctx.fillStyle = coreGrad;
  ctx.beginPath();
  ctx.arc(optX, optY, coreR * 2.2, 0, Math.PI * 2);
  ctx.fill();

  // Iconic curved cyan-white optical glass specular catchlights
  ctx.save();
  ctx.strokeStyle = 'rgba(210, 238, 255, 0.48)';
  ctx.lineWidth = S * 0.012;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, lensR * 0.8, -Math.PI * 0.84, -Math.PI * 0.56);
  ctx.stroke();

  ctx.strokeStyle = 'rgba(185, 224, 255, 0.24)';
  ctx.lineWidth = S * 0.007;
  ctx.beginPath();
  ctx.arc(cx, cy, lensR * 0.82, Math.PI * 0.16, Math.PI * 0.34);
  ctx.stroke();

  // Crisp upper-left oval catchlight dot
  ctx.fillStyle = 'rgba(235, 248, 255, 0.65)';
  ctx.beginPath();
  ctx.ellipse(cx - lensR * 0.36, cy - lensR * 0.38, lensR * 0.09, lensR * 0.045, -0.75, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ctx.restore();
  return [255, 72, 34];
}

/** Paint Halo: solid mint-cyan core in a dark well + 48-bar circular reactive spectrum ring. */
function paintHalo(
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  t: number,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const S = Math.min(W, H);
  const cx = W * 0.5 + clamp(out.gazeX || 0, -1, 1) * S * 0.025;
  const cy = H * 0.5 - clamp(out.gazeY || 0, -1, 1) * S * 0.025 + (out.breath || 0) * S * 0.006;

  const emotion = out.emotion || 'neutral';
  const speak = clamp(Math.max(out.jaw || 0, (out.energy || 0) * 1.2));
  const thinking = out.mode === 'thinking' || emotion === 'thinking';
  const alarm = emotion === 'angry' || emotion === 'scared';

  const coreCol: [number, number, number] = alarm ? [255, 118, 102] : [123, 227, 184];
  const restCol: [number, number, number] = alarm ? [255, 92, 74] : [139, 124, 255];
  const hotCol: [number, number, number] = alarm ? [255, 214, 96] : [255, 123, 200];

  ctx.clearRect(0, 0, W, H);
  const well = ctx.createRadialGradient(cx, cy, S * 0.04, cx, cy, S * 0.52);
  well.addColorStop(0, rgbStr(coreCol, 0.16 + speak * 0.14));
  well.addColorStop(0.55, 'rgba(8, 10, 20, 0.96)');
  well.addColorStop(1, 'rgba(3, 4, 10, 1)');
  ctx.fillStyle = well;
  ctx.fillRect(0, 0, W, H);

  const bars = 48;
  const innerR = S * 0.195;
  const maxReach = S * 0.165;
  const vowels = [out.lipAA || 0, out.lipEE || 0, out.lipIH || 0, out.lipOH || 0, out.lipOU || 0];

  ctx.save();
  ctx.translate(cx, cy);
  ctx.lineCap = 'round';
  const barW = Math.max(2.5, S * 0.011);

  for (let i = 0; i < bars; i++) {
    const theta = (i / bars) * Math.PI * 2 - Math.PI * 0.5;
    // Front/bottom weighting for voice reactivity (matching halo.py's design)
    const frontBias = 0.55 + 0.45 * Math.sin(theta + Math.PI * 0.5);
    const breath = 0.1 + 0.07 * Math.sin(t * 1.7 + i * 0.26);
    const thinkWave = thinking ? Math.max(0, Math.sin(theta * 2 - t * 4.5)) * 0.58 : 0;
    const vEnergy = vowels[i % vowels.length] * 0.45;
    const voiceMod = speak * frontBias * (0.65 + 0.35 * Math.sin(t * 14 + i * 0.85)) + vEnergy;
    const mag = clamp(breath + thinkWave + voiceMod, 0.06, 1.0);

    const col = mixRgb(restCol, hotCol, clamp((mag - 0.16) * 1.25));
    const len = maxReach * mag;
    const x0 = Math.cos(theta) * innerR;
    const y0 = Math.sin(theta) * innerR;
    const x1 = Math.cos(theta) * (innerR + len);
    const y1 = Math.sin(theta) * (innerR + len);

    ctx.strokeStyle = rgbStr(col, 0.45 + mag * 0.55);
    ctx.shadowColor = rgbStr(col, 0.75);
    ctx.shadowBlur = S * (0.012 + mag * 0.016);
    ctx.lineWidth = barW;
    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.lineTo(x1, y1);
    ctx.stroke();
  }

  // Solid luminous core inside dark well
  const coreR = S * (0.125 + Math.sin(t * 1.9) * 0.005 + speak * 0.02);
  const coreGrad = ctx.createRadialGradient(-coreR * 0.2, -coreR * 0.22, coreR * 0.08, 0, 0, coreR);
  coreGrad.addColorStop(0, '#f0fff8');
  coreGrad.addColorStop(0.45, rgbStr(coreCol, 0.98));
  coreGrad.addColorStop(1, rgbStr(mixRgb(coreCol, restCol, 0.45), 0.9));
  ctx.shadowColor = rgbStr(coreCol, 0.85);
  ctx.shadowBlur = S * 0.05;
  ctx.fillStyle = coreGrad;
  ctx.beginPath();
  ctx.arc(0, 0, coreR, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  return mixRgb(coreCol, hotCol, speak * 0.45);
}

/** Paint Orbs: 3D-projected dotted thought-orb constellation that morphs with mind state & speech. */
function paintOrbs(
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  t: number,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const S = Math.min(W, H);
  const cx = W * 0.5;
  const cy = H * 0.5;

  const emotion = out.emotion || 'neutral';
  const speak = clamp(Math.max(out.jaw || 0, (out.energy || 0) * 1.2));
  const thinking = out.mode === 'thinking' || emotion === 'thinking';
  const gx = clamp(out.gazeX || 0, -1, 1);
  const gy = clamp(out.gazeY || 0, -1, 1);

  const primary: [number, number, number] =
    emotion === 'love' ? [255, 138, 198]
    : emotion === 'angry' ? [255, 128, 92]
    : emotion === 'joy' || emotion === 'excited' ? [126, 242, 212]
    : [132, 198, 255];
  const secondary: [number, number, number] =
    thinking ? [178, 132, 255] : [96, 232, 216];

  ctx.clearRect(0, 0, W, H);
  const bg = ctx.createRadialGradient(cx, cy, S * 0.03, cx, cy, S * 0.52);
  bg.addColorStop(0, rgbStr(primary, 0.14 + speak * 0.12));
  bg.addColorStop(0.62, 'rgba(6, 10, 20, 0.96)');
  bg.addColorStop(1, 'rgba(2, 4, 10, 1)');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  const N = 168;
  const radius = S * (0.275 + speak * 0.035);
  const yaw = t * (thinking ? 0.72 : 0.34) + gx * 0.55;
  const pitch = Math.sin(t * 0.45) * 0.28 - gy * 0.45;
  const cyaw = Math.cos(yaw), syaw = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);

  const dots: Array<{ sx: number; sy: number; z: number; r: number; u: number }> = [];
  const golden = Math.PI * (3 - Math.sqrt(5));

  for (let i = 0; i < N; i++) {
    const f = i / N;
    let x = 0, y = 0, z = 0;

    if (speak > 0.12) {
      // Listening/Speaking: concentric undulating waveform rings
      const ring = i % 6;
      const a = (i / N) * Math.PI * 12 + t * (1.2 + ring * 0.18);
      const lat = ((ring / 5) - 0.5) * 1.45;
      const rr = Math.cos(lat) * (1 + speak * 0.24 * Math.sin(a * 3 + t * 8));
      x = Math.cos(a) * rr;
      z = Math.sin(a) * rr;
      y = Math.sin(lat) + speak * 0.16 * Math.sin(a * 4 - t * 10);
    } else if (thinking) {
      // Searching/Thinking: dotted Fibonacci globe with bright sweeping scan meridian
      y = 1 - f * 2;
      const rr = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      x = Math.cos(theta) * rr;
      z = Math.sin(theta) * rr;
    } else {
      // Working/Breathing: three braided tilted orbits
      const strand = i % 3;
      const a = f * Math.PI * 2 * 3 + t * (0.65 + strand * 0.18);
      const tiltA = (strand * Math.PI) / 3 + 0.35;
      const ox = Math.cos(a) * (0.92 + 0.08 * Math.sin(t * 2 + f * 12));
      const oy = Math.sin(a) * Math.cos(tiltA) * 0.88;
      const oz = Math.sin(a) * Math.sin(tiltA) * 0.88;
      x = ox; y = oy; z = oz;
    }

    // 3D rotation
    const rx = x * cyaw - z * syaw;
    const rz0 = x * syaw + z * cyaw;
    const ry = y * cp - rz0 * sp;
    const rz = y * sp + rz0 * cp;

    const persp = 2.6 / (2.6 - rz * 0.9);
    const sx = cx + rx * radius * persp;
    const sy = cy + ry * radius * persp;
    const scanBoost = thinking ? Math.max(0, 1 - Math.abs(rx - Math.sin(t * 2.2)) * 3.2) : 0;
    dots.push({
      sx,
      sy,
      z: rz,
      r: Math.max(1.8, S * (0.0052 + 0.0045 * ((rz + 1) * 0.5) + scanBoost * 0.0045) * persp),
      u: clamp((rz + 1) * 0.5 + scanBoost * 0.5),
    });
  }

  dots.sort((a, b) => a.z - b.z);
  for (const d of dots) {
    const col = mixRgb(secondary, primary, d.u);
    ctx.fillStyle = rgbStr(col, 0.22 + d.u * 0.78);
    ctx.beginPath();
    ctx.arc(d.sx, d.sy, d.r, 0, Math.PI * 2);
    ctx.fill();
  }

  return primary;
}

/** Paint Crazy Eyes: dual nested luminous concentric rings divided by a dark counter-rotating crosshair/iris. */
function paintCrazyEyes(
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  t: number,
): [number, number, number] {
  const W = ctx.canvas.width;
  const H = ctx.canvas.height;
  const S = Math.min(W, H);
  const cx = W * 0.5;
  const cy = H * 0.5 + (out.breath || 0) * S * 0.007;

  const emotion = out.emotion || 'neutral';
  const speak = clamp(Math.max(out.jaw || 0, (out.energy || 0) * 1.15));
  const gx = clamp(out.gazeX || 0, -1, 1);
  const gy = clamp(out.gazeY || 0, -1, 1);
  const headRoll = clamp(out.roll || 0, -0.35, 0.35) * 0.16;

  const glowCol: [number, number, number] =
    emotion === 'angry' ? [255, 118, 86]
    : emotion === 'love' ? [255, 146, 206]
    : emotion === 'joy' || emotion === 'excited' ? [156, 255, 214]
    : [180, 245, 255];

  ctx.clearRect(0, 0, W, H);
  const bg = ctx.createRadialGradient(cx, cy, S * 0.05, cx, cy, S * 0.55);
  bg.addColorStop(0, rgbStr(glowCol, 0.12));
  bg.addColorStop(0.65, 'rgba(7, 9, 14, 0.96)');
  bg.addColorStop(1, '#020306');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(headRoll);

  const spread = S * 0.205;
  const socketR = S * 0.165;
  const dilate = emotion === 'surprised' || emotion === 'scared' ? 0.72 : 1 + speak * 0.12;

  for (const side of [-1, 1] as const) {
    const blink = clamp(side < 0 ? (out.blinkL || 0) : (out.blinkR || 0));
    const open = clamp(1 - blink, 0.04, 1);
    const ex = side * spread;

    ctx.save();
    ctx.translate(ex, 0);
    ctx.scale(1, open);

    // Clip to socket
    ctx.beginPath();
    ctx.arc(0, 0, socketR * 1.08, 0, Math.PI * 2);
    ctx.clip();

    // Soft outer ambient halo
    const halo = ctx.createRadialGradient(0, 0, socketR * 0.25, 0, 0, socketR * 1.05);
    halo.addColorStop(0, rgbStr(glowCol, 0.32));
    halo.addColorStop(0.75, rgbStr(glowCol, 0.14));
    halo.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(0, 0, socketR * 1.05, 0, Math.PI * 2);
    ctx.fill();

    // Measured radial stack from crazy_eyes/eyes.py: bright ring at 0.70, dark gap at 0.40, donut core at 0.20
    const layers = [
      { at: 0.92, width: 0.07, alpha: 0.45, follow: 0.18 },
      { at: 0.70, width: 0.14, alpha: 0.96, follow: 0.36 },
      { at: 0.46, width: 0.06, alpha: 0.55, follow: 0.56 },
      { at: 0.21 * dilate, width: 0.12 * dilate, alpha: 1.0, follow: 0.78 },
    ];
    for (const L of layers) {
      const px = gx * socketR * 0.28 * L.follow;
      const py = -gy * socketR * 0.28 * L.follow;
      ctx.save();
      ctx.strokeStyle = rgbStr(glowCol, L.alpha);
      ctx.shadowColor = rgbStr(glowCol, 0.85);
      ctx.shadowBlur = S * 0.018;
      ctx.lineWidth = Math.max(2, socketR * L.width);
      ctx.beginPath();
      ctx.arc(px, py, Math.max(3, socketR * L.at), 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    // Counter-rotating dark crosshair/iris cuts (signature Crazy Eyes look)
    const crossX = gx * socketR * 0.22;
    const crossY = -gy * socketR * 0.22;
    const rot = t * side * (0.45 + speak * 0.9) + side * 0.35;
    ctx.save();
    ctx.translate(crossX, crossY);
    ctx.rotate(rot);
    ctx.strokeStyle = '#04060a';
    ctx.lineWidth = socketR * 0.11;
    ctx.beginPath();
    ctx.moveTo(-socketR * 1.05, 0);
    ctx.lineTo(socketR * 1.05, 0);
    ctx.moveTo(0, -socketR * 1.05);
    ctx.lineTo(0, socketR * 1.05);
    ctx.stroke();
    ctx.restore();

    ctx.restore();
  }

  ctx.restore();
  return glowCol;
}

/** Paint JP01 / Momo native display presets from ./jp01.js (matrix, emote, ring, tface, mochi_wave). */
function paintJp01(
  ctx: CanvasRenderingContext2D,
  preset: string,
  p: Record<string, unknown>,
  out: ProceduralDriverFrame,
  t: number,
  v: Record<string, unknown>,
): [number, number, number] {
  const faceMap = FACES as unknown as Record<string, { paint?: (...args: unknown[]) => unknown; ring?: number[] }>;
  const face = faceMap[preset] || faceMap.mochi_wave;
  const col = face?.paint?.(ctx, p, out.jaw || 0, {
    mood: out.emotion || 'neutral',
    reaction: null,
    t,
    v,
  });
  if (Array.isArray(col) && col.length >= 3) {
    return [Math.round(Number(col[0])), Math.round(Number(col[1])), Math.round(Number(col[2]))];
  }
  if (Array.isArray(face?.ring) && face.ring.length >= 3) {
    return [Math.round(face.ring[0]), Math.round(face.ring[1]), Math.round(face.ring[2])];
  }
  return [130, 210, 255];
}

export function paintProceduralFace(
  renderer: ProceduralRendererId,
  ctx: CanvasRenderingContext2D,
  out: ProceduralDriverFrame,
  style: Record<string, unknown>,
  t: number,
  faceState?: Record<string, unknown>,
  v?: Record<string, unknown>,
): [number, number, number] {
  switch (renderer) {
    case 'eve':
      return paintEve(ctx, out, t);
    case 'hal_9000':
      return paintHal9000(ctx, out, t);
    case 'halo':
      return paintHalo(ctx, out, t);
    case 'orbs':
      return paintOrbs(ctx, out, t);
    case 'crazy_eyes':
      return paintCrazyEyes(ctx, out, t);
    case 'jp01':
      return paintJp01(ctx, String(style.preset || 'mochi_wave'), faceState || {}, out, t, v || {});
  }
}
