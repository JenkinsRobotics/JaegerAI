// The stage: the face the avatar wears, from its own frozen files (faces.py). Jaeger's flat face (its locked look,
// look.json) is drawn with the flat face copied from Jaeger Avatar (face/); a pack's VRM (e.g. Vita) with Jaeger
// Avatar's VRM renderer (Vrm.tsx). The mood follows the agent's feeling and state; the mouth follows the voice.
import { lazy, Suspense, useEffect, useRef } from 'react';
import { FACE_MOODS, FaceAnimator } from './face/eyes.js';
import { fromPack, styledFace } from './face/styles.js';
import type { Face as Look } from './agent.ts';
import type { Playing } from './voice.ts';
import type { AvatarAction } from './Vrm.tsx';
const Vrm = lazy(() => import('./Vrm.tsx').then(m => ({ default: m.Vrm })));   // three.js loads only when a VRM face is worn

export function Stage({ look, mood, level, playing, action, maxFps = 30 }: { look: Look; mood: string; level: () => number; playing: () => Playing | null; action?: AvatarAction | null; maxFps?: number }) {
  if (look.kind === 'vrm' && look.model)
    return <Suspense fallback={<div className="face"><span className="face-name">{look.name}</span></div>}><Vrm face={look} mood={mood} playing={playing} action={action} maxFps={maxFps} /></Suspense>;
  if ((look.kind === 'image' || !look.style) && look.card)
    return <PortraitFace look={look} mood={mood} level={level} />;
  return <Face look={look} mood={mood} level={level} />;
}

/** 2D studio portrait avatar for character cards with a portrait image (reacts subtly to voice loudness & mood). */
function PortraitFace({ look, mood, level }: { look: Look; mood: string; level: () => number }) {
  const ring = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let raf = 0, smooth = 0;
    const tick = () => {
      raf = requestAnimationFrame(tick);
      if (document.hidden) return;
      smooth += (Math.min(1, level() * 5) - smooth) * 0.25;
      if (ring.current) {
        ring.current.style.setProperty('--speak', smooth.toFixed(3));
      }
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [level]);
  return (
    <div className="face portrait" data-mood={mood || 'neutral'}>
      <div className="portrait-frame" ref={ring}>
        <img className="card" src={look.card} alt={look.name} />
      </div>
      <span className="face-name">{look.name}{mood && mood !== 'neutral' ? ` · ${mood}` : ''}</span>
    </div>
  );
}

/** Which face to wear: Jaeger's own or a pack's. */
export function FacePicker({ faces, worn, onWear }: { faces: Look[]; worn: string; onWear: (id: string) => void }) {
  if (faces.length < 2) return null;
  return <div className="face-picker" role="radiogroup" aria-label="Face">{faces.map(f =>
    <button key={f.id} type="button" role="radio" aria-checked={f.id === worn} onClick={() => onWear(f.id)}>{f.name}</button>)}</div>;
}

function Face({ look, mood, level }: { look: Look; mood: string; level: () => number }) {
  const canvas = useRef<HTMLCanvasElement>(null), moodNow = useRef(mood);
  moodNow.current = mood;
  useEffect(() => {
    const c = canvas.current!, ctx = c.getContext('2d')!, face = styledFace(fromPack(look.style, look.name)), anim = new FaceAnimator();
    let raf = 0, last = -1, shown = 'neutral', since = 0, jaw = 0;
    const draw = (ms: number) => {
      raf = requestAnimationFrame(draw);
      if (document.hidden) { last = -1; return; }
      const t = ms / 1000, dt = last < 0 ? 0 : Math.min(t - last, .05); last = t;
      const w = c.width, h = c.height;
      const m = FACE_MOODS.includes(moodNow.current) ? moodNow.current : 'neutral';
      if (m !== shown) { shown = m; since = t; }
      jaw += (Math.min(1, level() * 6) - jaw) * .35;   // ponytail: loudness drives the mouth; visemes if it looks off
      const v = { jaw, faceMood: FACE_MOODS.indexOf(m) / (FACE_MOODS.length - 1), faceMoodAge: t - since, faceEnergy: 1,
        faceReaction: 0, faceProgress: 0, gazeX: 0, gazeY: 0 };
      ctx.fillStyle = '#000'; ctx.fillRect(0, 0, w, h);
      face.paint(ctx, anim.update(v, dt, t), jaw, { t, v });
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [look, level]);
  return <div className="face"><canvas ref={canvas} width={1024} height={1024} /><span className="face-name">{look.name}</span></div>;
}

