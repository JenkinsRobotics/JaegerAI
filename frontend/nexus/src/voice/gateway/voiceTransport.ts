// Backend transport for the shared Jaeger voice session (kept under /gateway/ per Nexus boundary rules).

export async function voiceFetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!resp.ok) {
    throw new Error(`Voice session request failed (${resp.status})`);
  }
  return (await resp.json()) as T;
}

export interface RawWakeSocket {
  send(chunk: ArrayBuffer | Uint8Array): void;
  close(): void;
}

export function openRawWakeSocket(
  onMessage: (data: string) => void,
  onError?: (err: Error) => void,
): RawWakeSocket {
  const proto = typeof location !== 'undefined' && location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = typeof location !== 'undefined' ? location.host : '127.0.0.1:8000';
  const ws = new WebSocket(`${proto}//${host}/api/audio/wake-stream`);
  ws.onmessage = (event) => {
    if (typeof event.data === 'string') onMessage(event.data);
  };
  ws.onerror = () => {
    onError?.(new Error('Wake stream connection failed'));
  };
  return {
    send(chunk) {
      if (ws.readyState === WebSocket.OPEN) ws.send(chunk);
    },
    close() {
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) ws.close();
    },
  };
}
