import { lazy, Suspense } from 'react';
import type { Face, RuntimeSnapshot } from '../runtime/types.ts';
import type { Playing, LiveVowels } from '../voice.ts';

const LazyStage = lazy(() => import('../Stage.tsx').then((m) => ({ default: m.Stage })));

const DEFAULT_FACE: Face = { id: 'jaeger', name: 'Jaeger', kind: 'flat' };

export function AvatarPanel({
  face = DEFAULT_FACE,
  runtime,
  level,
  vowels,
  playing,
}: {
  face?: Face;
  runtime: RuntimeSnapshot;
  level: () => number;
  vowels: () => LiveVowels;
  playing: () => Playing | null;
}) {
  return (
    <div className="jg-avatar-panel">
      <div className="jg-avatar-stage-wrap">
        <Suspense fallback={<p className="nx-zone-empty">Loading Avatar stage…</p>}>
          <LazyStage
            look={face}
            mood={runtime.mood}
            level={level}
            vowels={vowels}
            playing={playing}
            action={runtime.avatarAction}
            affect={runtime.avatarAffect}
            hud={runtime.avatarHud}
            offline={runtime.connection === 'offline'}
          />
        </Suspense>
      </div>
    </div>
  );
}
