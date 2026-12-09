/**
 * Living Avatar stage embed (ported cleanly from origin/jaeger-avatar).
 *
 * Probes the optional sibling JaegerAvatar app ONLY when explicitly configured
 * via localStorage["jaeger.avatar.app.url"] or when running on port 8791.
 * Inert under Vitest and when document.hidden is true.
 */
import { useEffect, useState } from "react";

const STORAGE_KEY = "jaeger.avatar.app.url";
const DEFAULT_URL = "http://127.0.0.1:8791";

function configuredAvatarUrl(): string | null {
  try {
    const val = localStorage.getItem(STORAGE_KEY)?.trim();
    return val ? val.replace(/\/+$/, "") : null;
  } catch {
    return null;
  }
}

export const avatarAppUrl = (): string => {
  return configuredAvatarUrl() || DEFAULT_URL;
};

const IS_TEST =
  typeof import.meta !== "undefined" &&
  Boolean((import.meta as { env?: { MODE?: string } }).env?.MODE === "test");

export function useAvatarApp(pollMs = 30000): boolean {
  const [up, setUp] = useState(false);
  useEffect(() => {
    if (IS_TEST) return;
    const explicitUrl = configuredAvatarUrl();
    const isSiblingHost = typeof location !== "undefined" && location.port === "8791";
    if (!explicitUrl && !isSiblingHost) return;
    const targetUrl = explicitUrl || DEFAULT_URL;

    let active = true;
    let currentCtrl: AbortController | null = null;
    const probe = () => {
      if (document.hidden || !active) return;
      currentCtrl?.abort();
      const ctrl = new AbortController();
      currentCtrl = ctrl;
      try {
        fetch(`${targetUrl}/health`, { mode: "no-cors", signal: ctrl.signal }).then(
          () => {
            if (active && !ctrl.signal.aborted) setUp(true);
          },
          () => {
            if (active && !ctrl.signal.aborted) setUp(false);
          },
        );
      } catch {
        if (active) setUp(false);
      }
    };
    const onVisibility = () => {
      if (!document.hidden) probe();
    };
    probe();
    const timer = window.setInterval(probe, pollMs);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      active = false;
      currentCtrl?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [pollMs]);
  return up;
}

export interface LiveAvatarAppProps {
  face?: string;
  compact?: boolean;
}

export function LiveAvatarApp({
  face = "vita",
  compact = false,
}: LiveAvatarAppProps) {
  return (
    <iframe
      className="jg-av-live"
      data-compact={compact || undefined}
      title={`Live avatar (${face})`}
      src={`${avatarAppUrl()}/?face=${encodeURIComponent(face)}&stream`}
      allow="autoplay"
      style={{
        display: "block",
        width: "100%",
        aspectRatio: compact ? "1 / 1" : "3 / 4",
        minHeight: compact ? 180 : 320,
        border: 0,
        borderRadius: 12,
        background: "#000",
      }}
    />
  );
}
