import { useEffect, useState, useSyncExternalStore } from 'react';
import type { Gateway } from '../gateway/index.ts';
import { ChatController, type ChatControllerOptions } from './controller.ts';

export function usePaneController(
  host: Gateway,
  options: ChatControllerOptions,
  provided?: ChatController,
  onReady?: (controller: ChatController) => void,
) {
  // The host owns the primary connection. Only a secondary pane owns its socket.
  const [pane] = useState(() => {
    const client = options.secondary && !provided ? host.createSessionClient?.() : undefined;
    if (options.secondary && !provided && !client) throw new Error('Split chat requires an independent session client');
    return { client, controller: provided ?? new ChatController(client ?? host, options), onReady };
  });
  const { controller } = pane;
  const [ready, setReady] = useState(false);
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
  useEffect(() => {
    let alive = true;
    void controller.start().then(() => {
      if (!alive) return;
      setReady(true);
      pane.onReady?.(controller);
    });
    return () => {
      alive = false;
      void controller.dispose();
      pane.client?.close();
    };
  }, [controller, pane]);
  return { controller, state, ready, gateway: controller.gateway };
}
