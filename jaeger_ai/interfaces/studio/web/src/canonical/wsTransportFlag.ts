/**
 * Feature flag and endpoint resolution for routing Studio chat through the
 * canonical `/v1/rpc/ws` JSON-RPC WebSocket transport.
 *
 * Canonical `/v1/rpc/ws` is ON by default in JaegerAI 1.0.8.
 * Explicit opt-out remains available via `?ws_chat=0`, `?transport=sse`,
 * `localStorage.setItem("jaeger.studio.canonical_ws_chat", "0")`, or
 * `/ui/config` setting `canonical_ws_chat: false`.
 */

export const STUDIO_WS_FLAG_STORAGE_KEY = "jaeger.studio.canonical_ws_chat";
export const STUDIO_WS_URL_STORAGE_KEY = "jaeger.studio.gateway_ws_url";

let runtimeGatewayWsUrl = "";
let runtimeCanonicalWsDefault = true;
let runtimeOperatorHostAvailable = false;

export function setStudioGatewayWsUrl(url: string | null | undefined): void {
  runtimeGatewayWsUrl = typeof url === "string" ? url.trim() : "";
}

export function getRuntimeStudioGatewayWsUrl(): string {
  return runtimeGatewayWsUrl;
}

export function setStudioCanonicalWsDefault(enabled: boolean): void {
  runtimeCanonicalWsDefault = Boolean(enabled);
}

export function setStudioOperatorHostAvailable(available: boolean): void {
  runtimeOperatorHostAvailable = Boolean(available);
}

export function isStudioOperatorHostAvailable(): boolean {
  return runtimeOperatorHostAvailable;
}

function readSearchParams(search?: string): URLSearchParams {
  if (typeof search === "string") return new URLSearchParams(search);
  if (typeof window !== "undefined") return new URLSearchParams(window.location.search);
  return new URLSearchParams();
}

function readStorage(storage?: Pick<Storage, "getItem"> | null): Pick<Storage, "getItem"> | null {
  if (storage !== undefined) return storage;
  if (typeof localStorage !== "undefined") return localStorage;
  return null;
}

function isLoopbackHost(hostname: string): boolean {
  const low = hostname.trim().toLowerCase();
  return low === "127.0.0.1" || low === "localhost" || low === "::1" || low === "[::1]";
}

function isLoopbackWsUrl(rawUrl: string): boolean {
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return isLoopbackHost(parsed.hostname);
  } catch {
    return /^wss?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(\/|$)/i.test(trimmed);
  }
}

export function isStudioCanonicalWsEnabled(
  search?: string,
  storage?: Pick<Storage, "getItem"> | null,
  pageLocation?: { protocol?: string; hostname?: string } | null,
): boolean {
  const params = readSearchParams(search);
  const queryFlag = (params.get("ws_chat") ?? "").trim().toLowerCase();
  const transport = (params.get("transport") ?? "").trim().toLowerCase();

  if (queryFlag === "0" || queryFlag === "false" || queryFlag === "off" || transport === "sse" || transport === "http") {
    return false;
  }
  if (queryFlag === "1" || queryFlag === "true" || queryFlag === "on" || transport === "ws" || transport === "canonical-ws") {
    return true;
  }

  const store = readStorage(storage);
  if (store) {
    try {
      const saved = (store.getItem(STUDIO_WS_FLAG_STORAGE_KEY) ?? "").trim().toLowerCase();
      if (saved === "0" || saved === "false" || saved === "off") return false;
      if (saved === "1" || saved === "true" || saved === "on") return true;
    } catch {
      // Fall through to default when storage is restricted.
    }
  }

  // When accessed over HTTPS or a remote host (e.g. Tailscale Serve on iPhone/iPad/Safari)
  // behind Studio's operator host (:8798), a loopback ws://127.0.0.1:33418 URL is unreachable
  // (blocked by Mixed Content or pointing to the client device itself). Fall back to Studio's
  // same-origin HTTPS operator host transport unless an explicit non-loopback ?ws= URL was given.
  if (runtimeOperatorHostAvailable && runtimeCanonicalWsDefault) {
    const loc = pageLocation ?? (typeof window !== "undefined" ? window.location : null);
    const proto = String(loc?.protocol || "").toLowerCase();
    const host = String(loc?.hostname || "");
    const remoteOrHttps = proto === "https:" || (host !== "" && !isLoopbackHost(host));
    if (remoteOrHttps) {
      const explicitWs = (params.get("ws") ?? "").trim();
      const targetWs = explicitWs || runtimeGatewayWsUrl;
      if (targetWs && (isLoopbackWsUrl(targetWs) || (proto === "https:" && targetWs.toLowerCase().startsWith("ws://")))) {
        return false;
      }
    }
  }

  return runtimeCanonicalWsDefault;
}

export function resolveStudioGatewayWsUrl(
  search?: string,
  storage?: Pick<Storage, "getItem"> | null,
): string {
  const params = readSearchParams(search);
  const fromQuery = (params.get("ws") ?? "").trim();
  if (fromQuery) return fromQuery;

  if (runtimeGatewayWsUrl) return runtimeGatewayWsUrl;

  const store = readStorage(storage);
  if (store) {
    try {
      const saved = (store.getItem(STUDIO_WS_URL_STORAGE_KEY) ?? "").trim();
      if (saved) return saved;
    } catch {
      // Ignore storage access errors in restricted WebViews.
    }
  }

  if (typeof window !== "undefined" && window.location?.origin) {
    return window.location.origin;
  }
  return "http://127.0.0.1:33418";
}

export function resolveStudioGatewayWsToken(search?: string): string | undefined {
  const params = readSearchParams(search);
  const tok = (params.get("token") ?? "").trim();
  return tok || undefined;
}
