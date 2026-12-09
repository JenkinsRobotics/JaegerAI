import { useCallback, useEffect, useRef, useState } from "react";

export function OfflineBanner() {
  const [browserOffline, setBrowserOffline] = useState(() =>
    typeof navigator !== "undefined" ? navigator.onLine === false : false,
  );
  const [gatewayUnreachable, setGatewayUnreachable] = useState(false);
  const [checking, setChecking] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const probe = useCallback(async () => {
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      setBrowserOffline(true);
      return;
    }
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const timer = window.setTimeout(() => ctrl.abort(), 3000);
    setChecking(true);
    try {
      const res = await fetch("/health", { cache: "no-store", signal: ctrl.signal });
      setGatewayUnreachable(!res.ok && res.status >= 500);
    } catch {
      if (!ctrl.signal.aborted) setGatewayUnreachable(true);
    } finally {
      window.clearTimeout(timer);
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    const onOffline = () => setBrowserOffline(true);
    const onOnline = () => {
      setBrowserOffline(false);
      void probe();
    };
    const onUnreachable = () => setGatewayUnreachable(true);
    const onReachable = () => setGatewayUnreachable(false);
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    window.addEventListener("jaeger:gateway-unreachable", onUnreachable);
    window.addEventListener("jaeger:gateway-online", onReachable);
    return () => {
      abortRef.current?.abort();
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("jaeger:gateway-unreachable", onUnreachable);
      window.removeEventListener("jaeger:gateway-online", onReachable);
    };
  }, [probe]);

  if (!browserOffline && !gatewayUnreachable) return null;

  return (
    <div
      className="jg-offline-banner jg-glass-chrome"
      role="status"
      aria-live="polite"
      style={{
        position: "fixed",
        bottom: "calc(16px + env(safe-area-inset-bottom, 0px))",
        left: "50%",
        transform: "translateX(-50%)",
        zIndex: 9999,
        display: "inline-flex",
        alignItems: "center",
        gap: "10px",
        padding: "8px 14px",
        borderRadius: "999px",
        border: "1px solid var(--jg-border-strong, rgba(255,255,255,0.18))",
        background: "var(--jg-glass-bg, rgba(20,25,35,0.92))",
        color: "var(--jg-text, #e6edf7)",
        fontSize: "13px",
        boxShadow: "0 8px 24px rgba(0,0,0,0.35)",
      }}
    >
      <span>{browserOffline ? "Offline — waiting for network" : "Gateway unreachable — reconnecting…"}</span>
      <button
        type="button"
        disabled={checking}
        onClick={() => void probe()}
        style={{
          appearance: "none",
          border: "1px solid var(--jg-border-strong, rgba(255,255,255,0.2))",
          background: "transparent",
          color: "inherit",
          borderRadius: "999px",
          padding: "4px 10px",
          font: "inherit",
          cursor: "pointer",
        }}
      >
        {checking ? "Checking…" : "Retry"}
      </button>
    </div>
  );
}
