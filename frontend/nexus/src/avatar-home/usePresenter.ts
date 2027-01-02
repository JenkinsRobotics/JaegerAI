import { useCallback, useEffect, useRef, useState } from 'react';
import type { Gateway } from '../gateway/types.ts';
import { avatarProductionActive } from '../gateway/characters.ts';
import { voice } from '../voice.ts';
import { presenterScript } from './presenter.ts';

// Own only the audition audio. Stopping a take must never cancel an agent's speech.
export function usePresenter(gateway: Gateway | undefined, model: string | undefined) {
  const [speaker] = useState(voice);
  const [phase, setPhase] = useState<'idle' | 'loading' | 'playing'>('idle');
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  const stop = useCallback(() => {
    pending.current?.abort();
    pending.current = null;
    speaker.stop();
    setPhase('idle');
  }, [speaker]);

  useEffect(() => {
    setError('');
    return stop;
  }, [model, stop]);
  useEffect(() => () => speaker.dispose(), [speaker]);

  const toggle = useCallback(async () => {
    if (pending.current) return stop();
    if (!model || !gateway?.composer?.speak) return;
    const request = new AbortController();
    pending.current = request;
    setError('');
    setPhase('loading');
    try {
      speaker.unlock();
      if (!await avatarProductionActive(request.signal)) {
        if (!request.signal.aborted) setError('Enable Avatar Production Studio in Settings → Plugins.');
        return;
      }
      if (request.signal.aborted) return;
      const response = await gateway.composer.speak(presenterScript, {
        format: 'pcm', voice: 'af_heart', signal: request.signal,
      });
      if (request.signal.aborted) return;
      if (!response.pcm) throw Error('No PCM response');
      speaker.play(response.pcm, response.rate || 24000);
      setPhase('playing');
      await speaker.idle();
    } catch {
      if (!request.signal.aborted) setError('Could not play the presenter preview. Check local voice settings.');
    } finally {
      if (pending.current === request) stop();
    }
  }, [gateway, model, speaker, stop]);
  return { speaker, phase, toggle, error };
}
