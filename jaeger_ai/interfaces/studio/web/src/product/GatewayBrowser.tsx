import { useEffect, useState } from "react";
import { parseSafeJson, parseSafeUrl } from "../ErrorBoundary";
import { subscribeStudioEvents } from "../sharedEvents";

export function GatewayBrowser({ session }: { session: string }) {
  const [target, setTarget] = useState<{ url: string; title?: string } | null>(null);
  useEffect(() => {
    return subscribeStudioEvents((event) => {
      const row = parseSafeJson<{ event?: string; session?: string; data?: { url?: unknown; title?: string } }>(event.data);
      if (!row || row.event !== "browser" || row.session !== session) return;
      const url = parseSafeUrl(row.data?.url);
      if (!url || url.origin === location.origin) return;
      setTarget({ url: url.href, title: row.data?.title });
    });
  }, [session]);
  return target ? <GatewayBrowserPane target={target} onClose={() => setTarget(null)} /> : null;
}

export function GatewayBrowserPane({
  target,
  onClose,
}: {
  target: { url: string; title?: string };
  onClose: () => void;
}) {
  const url = parseSafeUrl(target.url);
  if (!url) return null;
  const video =
    url.hostname === "youtu.be"
      ? url.pathname.slice(1)
      : ["www.youtube.com", "youtube.com"].includes(url.hostname)
        ? url.searchParams.get("v")
        : null;
  const src =
    video && /^[\w-]{11}$/.test(video)
      ? `https://www.youtube-nocookie.com/embed/${video}?autoplay=1&rel=0`
      : url.href;
  return (
    <aside className="gateway-browser" aria-label="Agent browser">
      <header>
        <strong>{target.title || url.hostname}</strong>
        <a href={url.href} target="_blank" rel="noreferrer">
          Open in browser ↗
        </a>
        <button aria-label="Close agent browser" onClick={onClose}>
          ×
        </button>
      </header>
      <iframe
        title={target.title || "Agent browser"}
        src={src}
        sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-presentation"
        allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
      />
      <small>If this site prevents embedding, use Open in browser.</small>
    </aside>
  );
}
