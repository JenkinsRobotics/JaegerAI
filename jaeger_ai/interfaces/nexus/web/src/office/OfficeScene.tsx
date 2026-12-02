import { useEffect, useRef, useState } from 'react';
import type { MotionMode, SceneDesk } from './useSceneDesks.ts';
import { LABELS } from './behavior.ts';
import './scene.css';

export function OfficeScene({
  desks,
  mode,
  compact = false,
  fallback,
  onSelect,
}: {
  desks: SceneDesk[];
  mode: MotionMode;
  compact?: boolean;
  fallback: string;
  onSelect?: (id: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const instance = useRef<import('./scene.js').OfficeScene | null>(null);
  const current = useRef({ desks, mode, onSelect });
  current.current = { desks, mode, onSelect };
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const ids = desks.map((d) => `${d.id}:${d.botId}`).join('|');
  useEffect(() => {
    let live = true;
    setFailed(false);
    setReady(false);
    let started = false;
    let generation = 0;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) {
          generation++;
          started = false;
          instance.current?.dispose();
          instance.current = null;
          setReady(false);
          return;
        }
        if (started) return;
        started = true;
        setFailed(false);
        const attempt = ++generation;
        void import('./scene.js')
          .then(async ({ OfficeScene: Scene, prepareRooms, disposeRooms }) => {
            if (!live || attempt !== generation || !host.current || !current.current.desks.length) return;
            const rooms = await prepareRooms(current.current.desks);
            if (!live || attempt !== generation || !host.current) {
              disposeRooms(rooms);
              return;
            }
            try {
              instance.current = new Scene(host.current, current.current.desks, {
                compact,
                roomAssets: rooms,
                mode: current.current.mode,
                onSelect: (id: string) => current.current.onSelect?.(id),
                onError: () => {
                  if (live) {
                    instance.current?.dispose();
                    instance.current = null;
                    setFailed(true);
                  }
                },
              });
              instance.current.update(current.current.desks, current.current.mode);
              setReady(true);
            } catch (error) {
              disposeRooms(rooms);
              console.warn('Office 3D initialization failed', error);
              if (live && attempt === generation) setFailed(true);
            }
          })
          .catch(() => {
            if (live && attempt === generation) setFailed(true);
          });
      },
      { rootMargin: '80px' },
    );
    if (host.current) observer.observe(host.current);
    return () => {
      live = false;
      observer.disconnect();
      instance.current?.dispose();
      instance.current = null;
    };
  }, [ids, compact]);
  useEffect(() => {
    instance.current?.update(desks, mode);
  }, [desks, mode]);
  const summary = desks.map((d) => `${d.name}: ${LABELS[d.sceneAction]}`).join('; ');
  return (
    <div className={`office-scene${compact ? ' compact' : ''}`} data-motion={mode}>
      <div ref={host} className="office-scene-canvas" role="img" aria-label={summary || 'Office scene loading'} />
      {(!ready || failed) && (
        <>
          <img src={fallback} alt="Office illustration" loading="lazy" className="office-scene-fallback" />
          <span className="office-scene-note">{failed ? 'Static preview · 3D unavailable' : 'Loading 3D room…'}</span>
        </>
      )}
      {!compact && (
        <div className="office-scene-legend" aria-label="Agent scene activity">
          {desks.map((d) => (
            <button key={d.id} type="button" onClick={() => onSelect?.(d.id)} data-action={d.sceneAction}>
              <strong>{d.name}</strong>
              <span>{LABELS[d.sceneAction]}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
