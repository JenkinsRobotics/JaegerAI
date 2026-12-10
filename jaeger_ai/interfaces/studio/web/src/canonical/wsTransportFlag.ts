/**
 * Feature flag and endpoint resolution for routing Studio's existing chat
 * through the canonical `/v1/rpc/ws` WebSocket transport.
 *
 * Strictly OFF by default so `:8798` and existing Studio behavior stay intact
 * until explicitly opted in via `?ws_chat=1`, `?transport=ws`, or
 * `localStorage.setItem("jaeger.studio.canonical_ws_chat", "1")`.
 */

export const STUDIO_WS_FLAG_STORAGE_KEY = "jaeger.studio.canonical_ws_chat";
export const STUDIO_WS_URL_STORAGE_KEY = "jaeger.studio.gateway_ws_url";

let runtimeGatewayWsUrl = "";

export function setStudioGatewayWsUrl(url: string | null | undefined): void {
  runtimeGatewayWsUrl = typeof url === "string" ? url.trim() : "";
}

export function getRuntimeStudioGatewayWsUrl(): string {
  return runtimeGatewayWsUrl;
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

export function isStudioCanonicalWsEnabled(
  search?: string,
  storage?: Pick<Storage, "getItem"> | null,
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
  if (!store) return false;
  try {
    const saved = (store.getItem(STUDIO_WS_FLAG_STORAGE_KEY) ?? "").trim().toLowerCase();
    return saved === "1" || saved === "true";
  } catch {
    return false;
  }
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
