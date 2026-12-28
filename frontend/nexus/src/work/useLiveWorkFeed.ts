import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { liveWorkStore, type LiveWorkFeedState } from './liveWorkStore.ts';

export interface UseLiveWorkFeedResult extends LiveWorkFeedState {
  refresh: () => void;
}

export function useLiveWorkFeed(options?: { projectId?: string }): UseLiveWorkFeedResult {
  const projectId = options?.projectId;

  const state = useSyncExternalStore(
    (onStoreChange) => liveWorkStore.subscribe(onStoreChange),
    () => liveWorkStore.getState(),
    () => liveWorkStore.getState(),
  );

  useEffect(() => {
    return liveWorkStore.acquire(projectId ? { projectId } : undefined);
  }, [projectId]);

  const refresh = useCallback(() => {
    void liveWorkStore.refresh();
  }, []);

  return {
    snapshot: state.snapshot,
    connection: state.connection,
    error: state.error,
    refresh,
  };
}
