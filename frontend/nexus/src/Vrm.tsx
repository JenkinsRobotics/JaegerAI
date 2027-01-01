// An artist-made VRM avatar (a pack's model, e.g. Vita, or any custom VRoid/VRM character card).
// Shares the exact same AvatarPerformanceDriver (Rig) as 2D flat faces and portrait cards, plus
// universal .vrma & Mixamo .fbx clip retargeting via VrmChar.playClip().
import { useEffect, useRef, useState } from 'react';
import { AvatarPerformanceDriver, type AvatarAction, type AvatarAffectEvent } from './avatarDriver.ts';
import { VrmChar } from './vrm/render-vrm.js';
import type { Face } from './gateway/agent.ts';
import type { LiveVowels, Playing } from './voice.ts';

export type { AvatarAction };

export function Vrm({
  face,
  mood,
  level,
  vowels,
  playing,
  action,
  affect,
  maxFps = 30,
}: {
  face: Face;
  mood: string;
  level?: () => number;
  vowels?: () => LiveVowels;
  playing: () => Playing | null;
  action?: AvatarAction | null;
  affect?: AvatarAffectEvent | null;
  maxFps?: number;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const moodNow = useRef(mood);
  const actionNow = useRef<AvatarAction | null>(action ?? null);
  const affectNow = useRef<AvatarAffectEvent | null>(affect ?? null);
  const fpsNow = useRef(maxFps);
  const [attempt, retry] = useState(0);
  const [note, setNote] = useState('Loading…');
  moodNow.current = mood;
  actionNow.current = action ?? null;
  affectNow.current = affect ?? null;
  fpsNow.current = maxFps;

  useEffect(() => {
    const el = box.current!;
    const c = document.createElement('canvas');
    const ov = document.createElement('canvas');
    ov.style.cssText = c.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block';
    el.append(c, ov);
    const ch = new VrmChar(c, ov, face.model!) as VrmChar & {
      onProgress?: (p: number) => void;
      playClip?: (url: string, opts?: { loop?: boolean; fadeIn?: number }) => Promise<boolean>;
      stopClip?: (fadeOut?: number) => void;
    };
    const driver = new AvatarPerformanceDriver(face.id);
    let disposed = false;
    setNote('Loading…');
    ch.onProgress = (p: number) => !disposed && setNote(`Loading ${Math.round(p * 100)}%`);
    ch.loaded.then(() => { if (!disposed) setNote(''); }, () => {
      if (!disposed) setNote('Could not load ' + face.name + '. Check the installed avatar pack.');
    });

    const onMove = (ev: PointerEvent) => {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const nx = ((ev.clientX - r.left) / r.width - 0.5) * 2;
      const ny = -((ev.clientY - r.top) / r.height - 0.5) * 2;
      driver.lookAt(nx * 0.85, ny * 0.7);
    };
    const onLeave = () => driver.releaseLook();
    const host = wrap.current ?? el;
    host.addEventListener('pointermove', onMove, { passive: true });
    host.addEventListener('pointerleave', onLeave, { passive: true });

    let raf = 0;
    let last = -1;
    let lastDraw = 0;
    let seenClipActionId = 0;
    const frame = (ms: number) => {
      raf = requestAnimationFrame(frame);
      if (document.hidden) { last = -1; return; }   // zero GPU work while window/tab is hidden
      const cap = fpsNow.current;
      if (cap <= 0) return;                        // paused by System Pressure Guard to protect WindowServer
      const minGap = 1000 / Math.max(10, Math.min(60, cap));
      if (lastDraw && ms - lastDraw < minGap) return;
      lastDraw = ms;
      const t = ms / 1000;
      const dt = last < 0 ? 0 : Math.min(0.05, t - last);
      last = t;
      const act = actionNow.current;
      if (act && act.id !== seenClipActionId && act.clip) {
        seenClipActionId = act.id;
        if (act.clip === 'stop') ch.stopClip?.();
        else void ch.playClip?.(act.clip, { loop: false }).catch(() => undefined);
      }
      driver.step({
        mood: moodNow.current,
        playing: playing(),
        level: level ? level() : 0,
        vowels: vowels ? vowels() : null,
        action: act,
        affect: affectNow.current,
      }, dt);
      const dpr = Math.min(devicePixelRatio || 1, 2);
      const W = Math.round(el.clientWidth * dpr);
      const H = Math.round(el.clientHeight * dpr);
      if (W && H) ch.draw(driver.rig, W, H, dt);
    };
    raf = requestAnimationFrame(frame);
    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      host.removeEventListener('pointermove', onMove);
      host.removeEventListener('pointerleave', onLeave);
      try { ch.gbuf?.dispose(); ch.shadow?.dispose(); ch.r.dispose(); } catch { /* ignore */ }
      el.replaceChildren();
    };
  }, [face.model, face.name, level, vowels, playing, attempt]);

  return (
    <div className="face vrm" ref={wrap}>
      <div className="vrm-box" ref={box} />
      {note ? <span role="status" className="vrm-note">{note}
        {note.startsWith('Could not') && <button type="button" onClick={() => retry(n => n+1)}>Retry</button>}
      </span> : null}
      <span className="face-name">{face.name}</span>
    </div>
  );
}
