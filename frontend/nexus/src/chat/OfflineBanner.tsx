// A banner shown while the gateway is unreachable: the socket is not open, or the health check failed.
import { RefreshCw, WifiOff } from 'lucide-react';
import { isOffline, type ChatState } from './state.ts';

export function OfflineBanner({ state, onReconnect }: { state: ChatState; onReconnect: () => void }) {
  if (!isOffline(state)) return null;
  const reason = state.connection === 'closed'
    ? 'Connection to the gateway is closed.'
    : state.connection === 'connecting'
      ? 'Connecting to the gateway…'
      : state.healthFailed
        ? 'The gateway did not answer its health check.'
        : 'Gateway status unknown.';
  const busy = state.connection === 'connecting';
  return (
    <div className="nx-chat-offline" role="status" aria-live="polite">
      <WifiOff size={15} />
      <span>{reason} Messages cannot be sent until it is back.</span>
      <button type="button" className="nx-chat-offline-retry" onClick={onReconnect} disabled={busy}>
        <RefreshCw size={13} /> {busy ? 'Connecting…' : 'Reconnect'}
      </button>
    </div>
  );
}
