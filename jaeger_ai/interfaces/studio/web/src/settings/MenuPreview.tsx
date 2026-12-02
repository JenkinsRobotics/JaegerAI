import { useEffect, useRef, useState } from "react";
import type { Settings, State } from "../types";

export function MenuPreview({
  appearance,
  state,
}: {
  appearance: Settings["appearance"];
  state: State;
}) {
  const classic = appearance.menu_style === "classic";
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(470);
  useEffect(() => {
    const resize = (event: MessageEvent) => {
      if (
        event.origin !== location.origin ||
        event.source !== frame.current?.contentWindow ||
        event.data?.type !== "jaeger-menu-preview-size"
      )
        return;
      if (
        typeof event.data.height === "number" &&
        Number.isFinite(event.data.height)
      )
        setHeight(Math.max(112, Math.min(700, event.data.height + 2)));
    };
    window.addEventListener("message", resize);
    return () => window.removeEventListener("message", resize);
  }, []);
  return (
    <div className="menu-design-preview" aria-label="Menu bar preview">
      <div
        className="menu-icon-preview"
        aria-label={`Selected menu icon: ${appearance.menu_icon}`}
      >
        {appearance.menu_icon === "pillbot" ? (
          <svg viewBox="0 0 18 18" width="18" height="18" aria-hidden="true">
            <path
              fill="currentColor"
              fillRule="evenodd"
              d="M9 2C5 2 3.3 4.8 3.3 9v2c0 3.3 2 5 5.7 5s5.7-1.7 5.7-5V9c0-4.2-1.7-7-5.7-7ZM6 7.5a1 1 0 0 1 2 0v2a1 1 0 0 1-2 0Zm4 0a1 1 0 0 1 2 0v2a1 1 0 0 1-2 0ZM7 12q2 2 4 0v1q-2 2-4 0Z"
            />
          </svg>
        ) : (
          <img
            alt="Selected menu icon"
            src={`/api/identity/menu.png?icon=${encodeURIComponent(appearance.menu_icon)}${appearance.menu_icon === "avatar" ? `&frame=${Math.floor(Date.now() / 2500)}` : ""}`}
          />
        )}
        <span>Jaeger AI</span>
      </div>
      {classic ? (
        <div className="classic-menu-preview" aria-label="Classic menu preview">
          <div>Open Jaeger AI</div>
          <div>Quick Ask…</div>
          <div>Floating Input…</div>
          <div>Rich TUI</div>
          <hr />
          <p>
            Agent: {state.status} · {state.queued} queued
          </p>
          <p>Model: {state.model || "not configured"}</p>
          <hr />
          {[
            "This robot",
            "Tasks & helpers",
            "Models",
            "Voice",
            "Settings",
            "Appearance / compare designs",
          ].map((item) => (
            <div key={item}>{item}</div>
          ))}
          <hr />
          <div>Start / reload agent</div>
          <div>Stop agent work</div>
          <div>Quit Jaeger AI</div>
        </div>
      ) : (
        <iframe
          ref={frame}
          style={{
            height,
            width: appearance.menu_style === "compact" ? 320 : 390,
            maxWidth: "100%",
          }}
          title={
            appearance.menu_style === "compact"
              ? "Lilith compact menu preview"
              : "Nexus menu preview"
          }
          className="menu-preview"
          tabIndex={-1}
          src={`/?surface=menu&preview=1&style=${appearance.menu_style}`}
        />
      )}
    </div>
  );
}

export function NativeMenuStatus() {
  const [status, setStatus] = useState<{
    menu_ready: boolean;
    error?: string;
  } | null>(null);
  useEffect(() => {
    let active = true;
    const read = () => {
      const api = (
        window as unknown as {
          pywebview?: {
            api?: {
              desktop_status?: () => Promise<{
                menu_ready: boolean;
                error?: string;
              }>;
            };
          };
        }
      ).pywebview?.api;
      if (api?.desktop_status)
        void api
          .desktop_status()
          .then((s) => {
            if (active) setStatus(s);
          })
          .catch(() => {
            if (active) setStatus({ menu_ready: false });
          });
    };
    read();
    const timer = setInterval(read, 2500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);
  return (
    <p role="status">
      {status?.menu_ready
        ? "The native menu bar is connected. Save appearance to apply your selections."
        : status
          ? `The native menu bar is reconnecting.${status.error ? ` ${status.error}` : ""}`
          : "The preview works here. Open the installed Jaeger AI app to use its native menu bar."}
    </p>
  );
}
