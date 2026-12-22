// Native macOS WKWebView AF_UNIX request proxy client for Mail Steward.
//
// Security invariants:
// - Never requests, receives, or caches raw bearer tokens in page JavaScript.
// - Never reads secrets from URL, hash, localStorage, sessionStorage, or DOM.
// - Never calls an unauthenticated local HTTP bootstrap endpoint.
// - Fails closed (returns null) outside the native macOS Jaeger WKWebView
//   (`window.webkit.messageHandlers.jaegerMailSteward`).
// - Restricts proxied requests strictly to `/v1/addons/mail-steward/*`.

export interface MailStewardNativeProxyRequest {
  method: 'GET' | 'PUT' | 'POST';
  path: string;
  body?: unknown;
}

export interface MailStewardNativeProxyResponse {
  status: number;
  data: Record<string, unknown>;
}

export interface MailStewardNativeProxy {
  isAvailable(): boolean;
  request(req: MailStewardNativeProxyRequest): Promise<MailStewardNativeProxyResponse | null>;
}

export type NativeMailStewardPostMessage = (
  payload: MailStewardNativeProxyRequest,
) => Promise<unknown>;

interface WebKitMailStewardGlobal {
  webkit?: {
    messageHandlers?: {
      jaegerMailSteward?: {
        postMessage?: NativeMailStewardPostMessage;
      };
    };
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function defaultPostMessage(): NativeMailStewardPostMessage | null {
  const host = globalThis as unknown as WebKitMailStewardGlobal;
  const handler = host.webkit?.messageHandlers?.jaegerMailSteward;
  if (!handler || typeof handler.postMessage !== 'function') return null;
  return (payload) => handler.postMessage!(payload);
}

function isAllowedMailStewardPath(path: string): boolean {
  return path.startsWith('/v1/addons/mail-steward/')
    && !path.includes('..')
    && !path.includes('%');
}

function parseProxyReply(raw: unknown): MailStewardNativeProxyResponse | null {
  if (!isRecord(raw)) return null;
  const status = typeof raw.status === 'number' && Number.isInteger(raw.status)
    ? raw.status
    : -1;
  if (status < 100 || status > 599) return null;
  if (!isRecord(raw.data)) return null;
  return { status, data: raw.data };
}

export function createNativeMailStewardProxy(options: {
  postMessage?: NativeMailStewardPostMessage | null;
} = {}): MailStewardNativeProxy {
  const resolvePoster = (): NativeMailStewardPostMessage | null => {
    if (options.postMessage !== undefined) return options.postMessage;
    return defaultPostMessage();
  };

  return {
    isAvailable(): boolean {
      return resolvePoster() !== null;
    },

    async request(req: MailStewardNativeProxyRequest): Promise<MailStewardNativeProxyResponse | null> {
      const poster = resolvePoster();
      if (!poster) return null;
      if (!isAllowedMailStewardPath(req.path)) return null;

      try {
        const payload: MailStewardNativeProxyRequest = req.body === undefined
          ? { method: req.method, path: req.path }
          : { method: req.method, path: req.path, body: req.body };
        const reply = await poster(payload);
        return parseProxyReply(reply);
      } catch (err) {
        const message = err instanceof Error && err.message
          ? err.message
          : 'Mail Steward native proxy request failed';
        return { status: 503, data: { ok: false, error: message } };
      }
    },
  };
}
