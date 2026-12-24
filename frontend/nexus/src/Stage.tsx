// The stage: the face the avatar wears, from its own frozen files (faces.py).
// ALL avatar types (2D flat/visor face, 3D VRM pack, 2D studio portrait) run on the exact same
// AvatarPerformanceDriver (spring-physics Rig: natural blinks, AIRI human saccades, Amica cursor look-at,
// 5-vowel lip-sync + live spectral formant fallback, speech emphasis, breathing, gestures, and drawFx particles)
// so EVERY character card achieves Vita-grade life and visual consistency.
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Clock, Maximize2, Minimize2, Sparkles } from 'lucide-react';
import { AvatarPerformanceDriver, type AvatarAction, type AvatarAffectEvent } from './avatarDriver.ts';
import { FACE_MOODS, FaceAnimator } from './face/eyes.js';
import {
  computeTargetDepthZ,
  createLocalClockHud,
  paintPillBot,
  resolvePillBotTheme,
  type PillBotFramingMode,
  type PillBotHudOverlay,
} from './face/pillbot.ts';
import { paintProceduralFace, resolveProceduralRenderer } from './face/procedural.ts';
import { fromPack, styledFace } from './face/styles.js';
import { drawFx } from './vrm/rig.js';
import type { Face as Look } from './runtime/types.ts';
import type { LiveVowels, Playing } from './voice.ts';
const Vrm = lazy(() => import('./Vrm.tsx').then(m => ({ default: m.Vrm })));   // three.js loads only when a VRM face is worn

export function Stage({
  look,
  mood,
  level,
  vowels,
  playing,
  action,
  affect,
  maxFps = 30,
  degraded = false,
  offline = false,
  hud = null,
}: {
  look: Look;
  mood: string;
  level: () => number;
  vowels?: () => LiveVowels;
  playing: () => Playing | null;
  action?: AvatarAction | null;
  affect?: AvatarAffectEvent | null;
  maxFps?: number;
  degraded?: boolean;
  offline?: boolean;
  hud?: PillBotHudOverlay | null;
}) {
  if (look.kind === 'vrm' && look.model) {
    return (
      <Suspense fallback={<div className="face"><span className="face-name">{look.name}</span></div>}>
        <Vrm face={look} mood={mood} level={level} vowels={vowels} playing={playing} action={action} affect={affect} maxFps={maxFps} />
      </Suspense>
    );
  }
  if ((look.kind === 'video' && look.video) || ((look.kind === 'image' || !look.style) && look.card)) {
    return <PortraitFace look={look} mood={mood} level={level} vowels={vowels} playing={playing} action={action} affect={affect} maxFps={maxFps} />;
  }
  return <Face look={look} mood={mood} level={level} vowels={vowels} playing={playing} action={action} affect={affect} maxFps={maxFps} degraded={degraded} offline={offline} hud={hud} />;
}

function attachPointerLook(el: HTMLElement, driver: AvatarPerformanceDriver) {
  const onMove = (ev: PointerEvent) => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const nx = ((ev.clientX - r.left) / r.width - 0.5) * 2;
    const ny = -((ev.clientY - r.top) / r.height - 0.5) * 2;
    driver.lookAt(nx * 0.85, ny * 0.7);
  };
  const onLeave = () => driver.releaseLook();
  el.addEventListener('pointermove', onMove, { passive: true });
  el.addEventListener('pointerleave', onLeave, { passive: true });
  return () => {
    el.removeEventListener('pointermove', onMove);
    el.removeEventListener('pointerleave', onLeave);
  };
}

/**
 * Vita-grade 2D studio portrait stage driven by the shared spring-physics Rig:
 * - 3D perspective head tilt/nod/shake/lean/breathing & cursor parallax
 * - Dynamic mood-tinted atmospheric halo & specular light sheen
 * - Shared drawFx floating emotion particles (♥, !, ?, …, ✦, ♪, z)
 * - Live 5-vowel formant voice ribbon synced to lipAA/EE/IH/OH/OU
 */
function PortraitFace({
  look,
  mood,
  level,
  vowels,
  playing,
  action,
  affect,
  maxFps = 30,
}: {
  look: Look;
  mood: string;
  level: () => number;
  vowels?: () => LiveVowels;
  playing: () => Playing | null;
  action?: AvatarAction | null;
  affect?: AvatarAffectEvent | null;
  maxFps?: number;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const ring = useRef<HTMLDivElement>(null);
  const fxCanvas = useRef<HTMLCanvasElement>(null);
  const barsRef = useRef<HTMLDivElement>(null);
  const moodNow = useRef(mood);
  const actionNow = useRef<AvatarAction | null>(action ?? null);
  const affectNow = useRef<AvatarAffectEvent | null>(affect ?? null);
  const fpsNow = useRef(maxFps);
  moodNow.current = mood;
  actionNow.current = action ?? null;
  affectNow.current = affect ?? null;
  fpsNow.current = maxFps;

  useEffect(() => {
    const driver = new AvatarPerformanceDriver(look.id);
    const detach = wrap.current ? attachPointerLook(wrap.current, driver) : undefined;
    let raf = 0;
    let last = -1;
    let lastDraw = 0;

    const tick = (ms: number) => {
      raf = requestAnimationFrame(tick);
      if (document.hidden) { last = -1; return; }
      const cap = fpsNow.current;
      if (cap <= 0) return;
      const minGap = 1000 / Math.max(10, Math.min(60, cap));
      if (lastDraw && ms - lastDraw < minGap) return;
      lastDraw = ms;

      const t = ms / 1000;
      const dt = last < 0 ? 0 : Math.min(0.05, t - last);
      last = t;

      const out = driver.step({
        mood: moodNow.current,
        playing: playing(),
        level: level(),
        vowels: vowels ? vowels() : null,
        action: actionNow.current,
        affect: affectNow.current,
      }, dt);

      const speak = Math.min(1, Math.max(out.jaw || 0, (out.energy || 0) * 1.15));
      const rCol = Math.round(Math.max(0, Math.min(1, out.tintR ?? 0.35)) * 255);
      const gCol = Math.round(Math.max(0, Math.min(1, out.tintG ?? 0.8)) * 255);
      const bCol = Math.round(Math.max(0, Math.min(1, out.tintB ?? 1)) * 255);
      const rgbStr = `${rCol}, ${gCol}, ${bCol}`;

      if (wrap.current) {
        wrap.current.style.setProperty('--mood-rgb', rgbStr);
        wrap.current.style.setProperty('--glow', (Math.max(0.5, out.glow || 1)).toFixed(3));
      }

      if (ring.current) {
        const tx = ((out.yaw || 0) * 7).toFixed(2);
        const ty = (-(out.pitch || 0) * 7 + (out.breath || 0) * 3 - (out.lift || 0) * 8 + (out.crouch || 0) * 8).toFixed(2);
        const rotY = ((out.yaw || 0) * 11).toFixed(2);
        const rotX = ((out.pitch || 0) * 9).toFixed(2);
        const rotZ = ((out.roll || 0) * 5.5).toFixed(2);
        const scale = (1 + (out.breath || 0) * 0.011 + (out.lean || 0) * 0.025 + speak * 0.018).toFixed(4);
        const sheenX = (50 + (out.yaw || 0) * 36).toFixed(1);
        const sheenY = (32 - (out.pitch || 0) * 30).toFixed(1);
        ring.current.style.setProperty('--speak', speak.toFixed(3));
        ring.current.style.setProperty('--mood-rgb', rgbStr);
        ring.current.style.setProperty('--sheen-x', `${sheenX}%`);
        ring.current.style.setProperty('--sheen-y', `${sheenY}%`);
        ring.current.style.transform =
          `perspective(900px) translate3d(${tx}px, ${ty}px, 0) rotateY(${rotY}deg) rotateX(${rotX}deg) rotateZ(${rotZ}deg) scale(${scale})`;
      }

      // Live 5-vowel voice ribbon synchronized to lipAA / lipEE / lipIH / lipOH / lipOU
      if (barsRef.current) {
        const vals = [out.lipOU || 0, out.lipOH || 0, out.lipAA || 0, out.lipEE || 0, out.lipIH || 0];
        const active = Math.max(speak, ...vals) > 0.03;
        barsRef.current.style.opacity = active ? '1' : '0';
        const children = barsRef.current.children;
        for (let i = 0; i < children.length && i < vals.length; i++) {
          const el = children[i] as HTMLElement;
          const h = Math.max(0.14, Math.min(1, vals[i] * 1.15 + speak * 0.35));
          el.style.transform = `scaleY(${h.toFixed(3)})`;
        }
      }

      // Shared Vita floating emotion particles (♥, !, ?, …, ✦, ♪, z, ha)
      if (fxCanvas.current && wrap.current) {
        const c = fxCanvas.current;
        const dpr = Math.min(devicePixelRatio || 1, 2);
        const W = Math.round(wrap.current.clientWidth * dpr);
        const H = Math.round(wrap.current.clientHeight * dpr);
        if (W && H) {
          if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
          const ctx = c.getContext('2d');
          if (ctx) {
            ctx.clearRect(0, 0, W, H);
            if (driver.rig.fx.length) {
              drawFx(ctx, driver.rig, W * 0.5, H * 0.34, Math.min(W, H) * 0.42, `rgb(${rgbStr})`);
            }
          }
        }
      }
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      detach?.();
    };
  }, [level, vowels, playing]);

  const badge = mood && mood !== 'neutral' ? mood : '';
  return (
    <div className="face portrait" ref={wrap} data-mood={mood || 'neutral'}>
      <div className="portrait-aura" aria-hidden="true" />
      <div className="portrait-frame" ref={ring}>
        {look.kind === 'video' && look.video ? (
          <video className="card" src={look.video} poster={look.card} autoPlay loop muted playsInline />
        ) : (
          <img className="card" src={look.card} alt={look.name} />
        )}
        <div className="portrait-sheen" aria-hidden="true" />
        <div className="portrait-voice-ribbon" ref={barsRef} aria-hidden="true">
          <span /><span /><span /><span /><span />
        </div>
      </div>
      <canvas className="portrait-fx" ref={fxCanvas} aria-hidden="true" />
      <span className="face-name">{look.name}{badge ? ` · ${badge}` : ''}</span>
    </div>
  );
}

/** Which face to wear, grouped cleanly into 3 consistent categories: Core, 3D VRM, and Living. */
export function FacePicker({ faces, worn, onWear }: { faces: Look[]; worn: string; onWear: (id: string) => void }) {
  const categoryOf = (f: Look): 'core' | 'vrm' | 'living' => {
    if (f.category === 'core' || f.category === 'vrm' || f.category === 'living') return f.category;
    if (f.kind === 'vrm') return 'vrm';
    if (f.kind === 'video' || f.kind === 'image') return 'living';
    return 'core';
  };
  const activeFace = faces.find(f => f.id === worn);
  const [cat, setCat] = useState<'core' | 'vrm' | 'living'>(() => (activeFace ? categoryOf(activeFace) : 'core'));
  useEffect(() => {
    if (activeFace) setCat(categoryOf(activeFace));
  }, [worn]);
  if (faces.length < 2) return null;
  const buckets = {
    core: faces.filter(f => categoryOf(f) === 'core'),
    vrm: faces.filter(f => categoryOf(f) === 'vrm'),
    living: faces.filter(f => categoryOf(f) === 'living'),
  };
  const visible = buckets[cat].length ? buckets[cat] : faces;
  return (
    <div className="face-picker" role="region" aria-label="Avatar picker">
      <div className="face-picker-cats" role="tablist" aria-label="Avatar category">
        {([['core', 'Core'], ['vrm', '3D VRM'], ['living', 'Living']] as const).map(([key, label]) =>
          buckets[key].length ? (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={cat === key}
              onClick={() => setCat(key)}
            >
              {label}
            </button>
          ) : null,
        )}
      </div>
      <div className="face-picker-list" role="radiogroup" aria-label="Face">
        {visible.map(f => (
          <button key={f.id} type="button" role="radio" aria-checked={f.id === worn} onClick={() => onWear(f.id)}>
            {f.name}
          </button>
        ))}
      </div>
    </div>
  );
}

/** 2D parametric face (built-in Pill-Bot / Translator anchor, or legacy visor/mochi/anime styles) driven by the shared Rig. */
function Face({
  look,
  mood,
  level,
  vowels,
  playing,
  action,
  affect,
  maxFps = 30,
  degraded = false,
  offline = false,
  hud = null,
}: {
  look: Look;
  mood: string;
  level: () => number;
  vowels?: () => LiveVowels;
  playing: () => Playing | null;
  action?: AvatarAction | null;
  affect?: AvatarAffectEvent | null;
  maxFps?: number;
  degraded?: boolean;
  offline?: boolean;
  hud?: PillBotHudOverlay | null;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const moodNow = useRef(mood);
  const actionNow = useRef<AvatarAction | null>(action ?? null);
  const affectNow = useRef<AvatarAffectEvent | null>(affect ?? null);
  const hudNow = useRef<PillBotHudOverlay | null>(hud ?? null);
  const localHudSeq = useRef(90000);
  const fpsNow = useRef(maxFps);
  const degradedNow = useRef(degraded);
  const offlineNow = useRef(offline);
  moodNow.current = mood;
  actionNow.current = action ?? null;
  affectNow.current = affect ?? null;
  if (hud && (!hudNow.current || hud.id !== hudNow.current.id)) {
    hudNow.current = hud;
  }
  fpsNow.current = maxFps;
  degradedNow.current = degraded;
  offlineNow.current = offline;

  const isPillBot = String((look.style as Record<string, unknown> | undefined)?.renderer || '') === 'pillbot';
  const procRenderer = !isPillBot ? resolveProceduralRenderer(look.style as Record<string, unknown> | undefined) : null;

  const [framing, setFraming] = useState<PillBotFramingMode>(() => {
    try {
      const saved = localStorage.getItem('nexus.pillbot.framing');
      return saved === 'full' || saved === 'close' ? saved : 'auto';
    } catch {
      return 'auto';
    }
  });
  const framingNow = useRef<PillBotFramingMode>(framing);
  framingNow.current = framing;
  const pointerNear = useRef(false);

  const cycleFraming = () => {
    setFraming(prev => {
      const next: PillBotFramingMode = prev === 'auto' ? 'full' : prev === 'full' ? 'close' : 'auto';
      try { localStorage.setItem('nexus.pillbot.framing', next); } catch { /* ignore */ }
      return next;
    });
  };

  const flashClock = () => {
    hudNow.current = createLocalClockHud(++localHudSeq.current, 5200);
  };

  useEffect(() => {
    const c = canvas.current!;
    const ctx = c.getContext('2d')!;
    const pillTheme = isPillBot ? resolvePillBotTheme(look.style) : null;
    const needsAnim = !isPillBot && (!procRenderer || procRenderer === 'jp01');
    const face = !isPillBot && !procRenderer ? styledFace(fromPack(look.style, look.name)) : null;
    const anim = needsAnim ? new FaceAnimator() : null;
    const driver = new AvatarPerformanceDriver(look.id);
    const detach = wrap.current ? attachPointerLook(wrap.current, driver) : undefined;
    const onEnter = () => { pointerNear.current = true; };
    const onLeave = () => { pointerNear.current = false; };
    const el = wrap.current;
    el?.addEventListener('pointerenter', onEnter, { passive: true });
    el?.addEventListener('pointerleave', onLeave, { passive: true });
    let raf = 0;
    let last = -1;
    let lastDraw = 0;
    // Critically-damped spring state for simulated 3D Z-depth (smooth step-back <-> playful lean-in to glass)
    let depthZ = -0.04;
    let depthVel = 0;

    const draw = (ms: number) => {
      raf = requestAnimationFrame(draw);
      if (document.hidden) { last = -1; return; }
      const cap = fpsNow.current;
      if (cap <= 0) return;
      const minGap = 1000 / Math.max(10, Math.min(60, cap));
      if (lastDraw && ms - lastDraw < minGap) return;
      lastDraw = ms;

      const t = ms / 1000;
      const dt = last < 0 ? 0 : Math.min(t - last, 0.05);
      last = t;

      // Keep Pill-Bot & native procedural canvas backing store matched to stage aspect ratio
      const dynamicAspect = Boolean(pillTheme || (procRenderer && procRenderer !== 'jp01'));
      if (dynamicAspect && el) {
        const cw = el.clientWidth;
        const ch = el.clientHeight;
        if (cw > 16 && ch > 16) {
          const dpr = Math.min(window.devicePixelRatio || 1, 2);
          const scaleCap = Math.min(dpr, 1024 / Math.max(cw, ch));
          const targetW = Math.max(120, Math.round(cw * scaleCap));
          const targetH = Math.max(120, Math.round(ch * scaleCap));
          if (Math.abs(c.width - targetW) > 2 || Math.abs(c.height - targetH) > 2) {
            c.width = targetW;
            c.height = targetH;
          }
        }
      } else if (!dynamicAspect && (c.width !== 1024 || c.height !== 1024)) {
        c.width = 1024;
        c.height = 1024;
      }

      const out = driver.step({
        mood: moodNow.current,
        playing: playing(),
        level: level(),
        vowels: vowels ? vowels() : null,
        action: actionNow.current,
        affect: affectNow.current,
      }, dt);

      let col: number[] | null = null;
      if (pillTheme) {
        const isLight = document.documentElement.dataset.light === 'true';
        const targetZ = computeTargetDepthZ(out, framingNow.current, pointerNear.current);
        if (dt > 0) {
          const stiffness = 18;
          const damping = 8.4;
          const acc = (targetZ - depthZ) * stiffness - depthVel * damping;
          depthVel += acc * dt;
          depthZ += depthVel * dt;
        } else {
          depthZ = targetZ;
        }
        col = paintPillBot(ctx, out, pillTheme, {
          t,
          nowMs: ms,
          isLight,
          degraded: degradedNow.current,
          offline: offlineNow.current,
          hud: hudNow.current,
          framing: framingNow.current,
          depthZ,
          pointerNear: pointerNear.current,
        });
      } else if (procRenderer) {
        const mName = FACE_MOODS.includes(out.emotion) ? out.emotion : 'neutral';
        const v = anim ? {
          fromRig: true,
          mode: out.mode,
          jaw: out.jaw,
          aa: out.lipAA,
          ee: out.lipEE,
          ih: out.lipIH,
          oh: out.lipOH,
          ou: out.lipOU,
          faceMood: FACE_MOODS.indexOf(mName) / (FACE_MOODS.length - 1),
          faceMoodAge: out.moodAge ?? 3,
          faceEnergy: 1,
          faceReaction: 0,
          faceProgress: 0,
          gazeX: out.gazeX,
          gazeY: out.gazeY,
          blinkL: out.blinkL,
          blinkR: out.blinkR,
          browL: out.browL,
          browR: out.browR,
          browTilt: out.tilt,
          lowLid: out.low,
          yaw: out.yaw,
          pitch: out.pitch,
          roll: out.roll,
          breath: out.breath,
          lift: out.lift,
          crouch: out.crouch,
        } : undefined;
        const animState = anim && v ? anim.update(v, dt, t) : undefined;
        col = paintProceduralFace(procRenderer, ctx, out, (look.style as Record<string, unknown>) || {}, t, animState, v);
      } else if (face && anim) {
        const mName = FACE_MOODS.includes(out.emotion) ? out.emotion : 'neutral';
        const v = {
          fromRig: true,
          mode: out.mode,
          jaw: out.jaw,
          aa: out.lipAA,
          ee: out.lipEE,
          ih: out.lipIH,
          oh: out.lipOH,
          ou: out.lipOU,
          faceMood: FACE_MOODS.indexOf(mName) / (FACE_MOODS.length - 1),
          faceMoodAge: out.moodAge ?? 3,
          faceEnergy: 1,
          faceReaction: 0,
          faceProgress: 0,
          gazeX: out.gazeX,
          gazeY: out.gazeY,
          blinkL: out.blinkL,
          blinkR: out.blinkR,
          browL: out.browL,
          browR: out.browR,
          browTilt: out.tilt,
          lowLid: out.low,
          yaw: out.yaw,
          pitch: out.pitch,
          roll: out.roll,
          breath: out.breath,
          lift: out.lift,
          crouch: out.crouch,
        };
        col = face.paint(ctx, anim.update(v, dt, t), out.jaw, { t, v });
      }
      // Shared Vita floating emotion particles (♥, !, ?, …, ✦, ♪, z, ha) rendered over 2D faces too
      if (driver.rig.fx.length) {
        const fxColor = Array.isArray(col) ? `rgb(${Math.round(col[0])},${Math.round(col[1])},${Math.round(col[2])})` : '#ffe9a8';
        drawFx(ctx, driver.rig, c.width * 0.5, c.height * 0.34, Math.min(c.width, c.height) * 0.36, fxColor);
      }
    };
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      detach?.();
      el?.removeEventListener('pointerenter', onEnter);
      el?.removeEventListener('pointerleave', onLeave);
    };
  }, [look, isPillBot, procRenderer, level, vowels, playing]);

  const framingLabel = framing === 'auto' ? 'Auto depth (playful lean-in)' : framing === 'full' ? 'Stepped back (full body)' : 'Close-up';

  return (
    <div className={`face${isPillBot ? ' pillbot' : ''}`} ref={wrap}>
      <canvas ref={canvas} width={1024} height={1024} />
      <span className="face-name">{look.name}</span>
      {isPillBot ? (
        <div className="face-hud-controls">
          <button
            type="button"
            className="face-hud-btn"
            title={`Perspective framing: ${framingLabel} (click to cycle)`}
            aria-label={`Avatar framing: ${framingLabel}`}
            onClick={cycleFraming}
          >
            {framing === 'auto' ? <Sparkles size={13} aria-hidden="true" />
              : framing === 'full' ? <Minimize2 size={13} aria-hidden="true" />
              : <Maximize2 size={13} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="face-hud-btn"
            title="Flash live LED clock on avatar"
            aria-label="Show clock on avatar"
            onClick={flashClock}
          >
            <Clock size={14} aria-hidden="true" />
          </button>
        </div>
      ) : null}
    </div>
  );
}
