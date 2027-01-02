import { captionCues } from './captions.ts';
import { VrmChar } from '../vrm/render-vrm.js';
import { AvatarPerformanceDriver } from '../avatarDriver.ts';
import { analyze, readWav } from '../vrm/voice.js';
import { rehearsalCue, presenterScript } from '../avatar-home/presenter.ts';
import { robotScene } from './robot.js';

const actor = document.getElementById('actor'),
  marks = document.getElementById('marks');
const canvas = document.createElement('canvas');
canvas.width = 1280;
canvas.height = 720;
const ctx = canvas.getContext('2d');
const smooth = (t, a, b) => {
  const v = Math.max(0, Math.min(1, (t - a) / (b - a)));
  return v * v * (3 - 2 * v);
};
function text(s, x, y, size, c, align = 'left', font = 'Arial') {
  ctx.fillStyle = c;
  ctx.font = 'bold ' + size + 'px ' + font;
  ctx.textAlign = align;
  ctx.fillText(s, x, y);
}
function rect(x, y, w, h, c, m = 0) {
  ctx.fillStyle = c;
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, m);
  ctx.fill();
}
const mint = '#71ffe1',
  ink = '#0a162b';
const captions = [
  [0.2, 'Look at this little robot.'],
  [1.65, 'Three boxes, one camera,'],
  [3.37, 'and exactly one job.'],
  [4.8, 'Put the red block in the right box.'],
  [6.85, 'Easy, right?'],
  [7.8, 'Watch that claw.'],
  [8.93, 'It missed!'],
  [9.54, 'Now check the replay.'],
  [10.86, 'The camera saw red,'],
  [12.25, 'but the shadow moved first.'],
  [13.8, 'So we changed one thing.'],
  [15.23, 'We moved the light.'],
  [16.49, 'And this time?'],
  [17.48, 'Nailed it!'],
];

// Quiet and stressed syllables change the amplitude of each directed look.
// A change of scene resets the gesture, while the skeleton springs carry the turn.
function direction(shot, index, elapsed, track, t) {
  const pos = Math.min(track.energy.length - 1, Math.floor(t / track.hop));
  const strength = 0.72 + 0.28 * (track.energy[pos] || 0);
  const phase = elapsed * (shot.emotion === 'thinking' ? 4.1 : 5.3) + index * 1.7;
  const show = shot.move === 'point' || shot.image || shot.visual === 'robot';
  return {
    id: index + 1,
    gesture: shot.gesture,
    emotion: shot.emotion,
    move: shot.move,
    pose: {
      yaw: (show ? -0.35 : -0.12) + strength * 0.38 * Math.cos(phase),
      pitch: 0.19 * Math.sin(phase + 0.3) + 0.08 * track.pitch[pos],
      roll: 0.26 * Math.sin(phase * 0.81 + index),
    },
  };
}

function wrap(value, width, font) {
  ctx.font = font;
  const lines = [];
  let line = '';
  for (const word of value.split(/\s+/)) {
    if (line && ctx.measureText(line + ' ' + word).width > width) {
      lines.push(line);
      line = '';
    }
    line = line ? line + ' ' + word : word;
  }
  if (line) lines.push(line);
  return lines;
}

function caption(line) {
  if (!line) return;
  ctx.font = 'bold 33px Arial';
  const w = Math.min(1190, ctx.measureText(line).width + 60);
  rect(640 - w / 2, 605, w, 64, '#060f22ed', 15);
  ctx.fillStyle = 'white';
  ctx.textAlign = 'center';
  ctx.fillText(line, 640, 648, w - 40);
}

function background(t, success) {
  const bg = ctx.createRadialGradient(895, 315, 30, 815, 280, 1020);
  bg.addColorStop(0, success ? '#246556' : '#304682');
  bg.addColorStop(0.65, '#122344');
  bg.addColorStop(1, ink);
  rect(0, 0, 1280, 720, bg);
  for (let i = 0; i < 40; i++)
    for (let j = 0; j < 23; j++) rect(i * 34 + ((t * 4) % 34), j * 34, 2, 2, '#ffffff16');
}

function chart(kind, t, accent, track, pos) {
  ctx.save();
  ctx.translate(331, 391);
  if (kind === 'signal') {
    for (let i = -19; i <= 19; i++) {
      const sample = track.energy[Math.floor(pos / track.hop) + i * 4] || 0;
      const h = 10 + sample * 179 + 26 * (1 + Math.cos(i * 0.36 + t * 3));
      rect(i * 14, -h / 2, 9, h, i === 0 ? 'white' : accent, 5);
    }
  } else {
    // Animated orbital diagram with depth-sorted satellites.
    const points = [];
    for (let i = 0; i < 3; i++) {
      const angle = (i * Math.PI) / 3 + 0.11 * t;
      ctx.strokeStyle = accent + '70';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.ellipse(0, 0, 196, 62, angle, 0, Math.PI * 2);
      ctx.stroke();
      const phase = t * (1.24 + i * 0.29) + i * 2;
      const u = 196 * Math.cos(phase),
        v = 62 * Math.sin(phase);
      points.push([
        u * Math.cos(angle) - v * Math.sin(angle),
        u * Math.sin(angle) + v * Math.cos(angle),
        Math.sin(phase),
      ]);
    }
    points.push([0, 0, 0]);
    for (const [x, y, z] of points.sort((a, b) => a[2] - b[2])) {
      const radius = z === 0 ? 49 + 4 * Math.sin(t * 3) : 18 + z * 5;
      const g = ctx.createRadialGradient(x - radius * 0.32, y - radius * 0.47, 1, x, y, radius);
      g.addColorStop(0, 'white');
      g.addColorStop(0.48, z === 0 ? accent : '#a0b7ff');
      g.addColorStop(1, '#344683');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.restore();
}

async function init({ wav, scenes, title, demo }) {
  const ch = new VrmChar(actor, marks, '/model.vrm');
  await ch.loaded;
  // The actor stands on the right but can point all the way across the image.
  // Shift the camera's projection so the actor layer always covers the full frame.
  const width = 1360, height = 800, anchor = 982;
  ch.cam.setViewOffset(width, height, width / 2 - anchor, 0, width, height);
  const { samples, sr } = readWav(Uint8Array.from(atob(wav), (c) => c.charCodeAt(0)).buffer);
  const track = analyze(samples, sr),
    driver = new AvatarPerformanceDriver('presenter');
  const robot = demo || scenes.some((s) => s.visual === 'robot' && !s.image) ? robotScene() : null;
  let index = 0,
    slide = null;
  for (const scene of scenes) {
    ctx.font = 'bold 33px Arial';
    scene.lines = captionCues(scene.text, line => ctx.measureText(line).width <= 980);
  }
  for (let i = 0; i < 32; i++) {
    driver.step({ mood: 'joy', playing: null, level: 0, action: null }, 1 / 30);
    ch.pose(driver.rig, 1 / 30);
  }
  window.drawFrame = async (t) => {
    while (index + 1 < scenes.length && scenes[index].end <= t) index++;
    const shot = scenes[index],
      elapsed = shot ? t - shot.start : t;
    const fraction = shot ? elapsed / (shot.end - shot.start) : t / track.dur;
    const clock = demo ? (t * 18.5) / track.dur : 18.5 * fraction;
    const s = (a, b) => smooth(clock, a, b),
      pulse = (a, b, c, d) => s(a, b) - s(c, d);
    const action = demo ? rehearsalCue(t, track.dur) : direction(shot, index, elapsed, track, t);
    const out = driver.step({ mood: action.emotion, playing: { id: 1, t, track }, action, level: 0 }, 1 / 30);
    ch.draw(driver.rig, width, height, 1 / 30, true);
    if (ch.gl.isContextLost()) throw Error('WebGL context lost');
    const replay = demo && clock >= 9.6 && clock < 13.8,
      hit = demo && clock >= 17.45;
    const accent = hit
      ? mint
      : replay
        ? '#ffcb69'
        : demo
          ? clock > 8.88 && clock < 9.6
            ? '#ff7987'
            : mint
          : [mint, '#ffa982', '#a5caff'][index % 3];
    const dolly = demo
      ? pulse(6.6, 6.94, 7.56, 7.98) + pulse(8.87, 9.04, 9.4, 9.68) + pulse(17.38, 17.56, 18.02, 18.54)
      : 0.22 + 0.18 * Math.sin(t * 1.43) + (shot.emotion === 'surprised' ? 0.7 : 0);
    const solo = !demo && !shot.image && shot.visual === 'studio';
    background(t, hit);
    rect(49, 41, 10, 24, accent, 3);
    ctx.font = 'bold 19px monospace';
    ctx.fillStyle = 'white';
    ctx.textAlign = 'left';
    ctx.fillText(title || (demo ? 'JAEGER   /   ROBOT LAB' : 'JAEGER   /   STUDIO'), 74, 60, 510);
    if (demo) {
      text(
        hit
          ? 'Perfect drop.'
          : clock >= 13.8
            ? 'Move the light.'
            : replay
              ? 'Watch the shadow.'
              : clock > 8.88
                ? 'Missed it!'
                : 'Can it sort by color?',
        46,
        129,
        56,
        accent,
      );
    } else {
      const lines = wrap(shot.headline, 570, 'bold 44px Arial');
      const y = solo ? 300 : 112;
      ctx.font = 'bold 44px Arial';
      ctx.fillStyle = accent;
      lines.forEach((line, i) => ctx.fillText(line, 48 - 16 * (1 - s(0, 1.5)), y + 49 * i, 570));
    }
    if (demo || (!shot.image && shot.visual === 'robot')) {
      const image = robot(clock, s, pulse);
      if (demo) ctx.drawImage(image, 4, 148, 677, 479);
      else ctx.drawImage(image, 35, 208, 572, 404);
    } else if (shot.image) {
      if (slide?.key !== shot.image) {
        const image = new Image();
        image.src = shot.image;
        await image.decode();
        slide = { key: shot.image, image };
        // WebGL buffers can be discarded while waiting for an image decode.
        ch.draw(driver.rig, width, height, 0, true);
      }
      const img = slide.image,
        scale = Math.min(554 / img.width, 372 / img.height);
      const w = img.width * scale,
        h = img.height * scale;
      ctx.drawImage(img, 325 - w / 2, 404 - h / 2, w, h);
    } else if (!solo) chart(shot.visual, t, accent, track, t);
    const h = (687 + 98 * dolly) * 800 / 680,
      w = h * width / height,
      x = 942 - h * anchor / height,
      y = -14 - 28 * dolly;
    ctx.drawImage(actor, x, y, w, h);
    ctx.drawImage(marks, x, y, w, h);
    const line = demo
      ? captions.filter((c) => c[0] <= clock).at(-1)?.[1]
      : (shot.lines.find(cue => fraction < cue.until) ?? shot.lines.at(-1)).text;
    caption(line);
    rect(48, 689, 1184, 4, '#ffffff28', 2);
    rect(48, 689, (1184 * t) / track.dur, 4, accent, 2);
    return [canvas.toDataURL('image/jpeg', 0.94).split(',')[1], out.jaw];
  };
}
window.presenter = { init, presenterScript };
