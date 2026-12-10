import "./theme-order";
import "./app.css";
import type { Config as BodyConfig } from "./robot/agent";
import { RichTUI } from "./RichTUI";
import { createRoot } from "react-dom/client";
import { Menu } from "./Menu";
import { App } from "./App";
import { CanonicalChatSurface } from "./canonical/CanonicalChatSurface";
import {
  setStudioCanonicalWsDefault,
  setStudioGatewayWsUrl,
  setStudioOperatorHostAvailable,
} from "./canonical/wsTransportFlag";
import { DisplayWindow } from "./DisplayWindow";
import { FloatingInput } from "./floating/FloatingInput";
import { OfflineBanner } from "./OfflineBanner";
import "./mac-controls.css";
import "./conversation-window.css";
import "./nexus-look.css";
import "./settings/preferences.css";
import "./product/responsive.css";

// The desktop app's windows draw under the macOS title bar: the shell leaves room for the window's buttons.
if (new URLSearchParams(location.search).get("titlebar") === "inset") document.documentElement.classList.add("nx-inset");

function registerServiceWorker() {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
  if (navigator.webdriver) return;
  if (document.documentElement.hasAttribute("data-jaeger-host")) return;
  const host = location.hostname;
  const isLoopback = host === "127.0.0.1" || host === "localhost" || host === "[::1]";
  if (location.protocol !== "https:" && !isLoopback) return;
  const surface = new URLSearchParams(location.search).get("surface");
  if (surface === "menu" || surface === "display" || surface === "floating") return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
  }, { once: true });
}

async function boot() {
  const surface = new URLSearchParams(location.search).get("surface");
  // Hard guard: never render the full Studio shell recursively inside an iframe.
  if (typeof window !== "undefined" && window.self !== window.top && surface !== "menu" && surface !== "display") {
    try {
      if (window.top && window.top.location.origin === location.origin) {
        window.top.location.replace(location.href);
      }
    } catch {
      /* cross-origin frame: refuse recursive mount */
    }
    return;
  }
  registerServiceWorker();
  const cfg: Partial<BodyConfig> & {
    runtime?: string;
    gateway_ws_url?: string;
    canonical_ws_chat?: boolean;
    has_operator_host?: boolean;
  } =
    surface === "canonical-chat"
      ? {}
      : await fetch('/ui/config').then(r => r.ok ? r.json() : {}).catch(() => ({}));
  if (cfg.gateway_ws_url) setStudioGatewayWsUrl(cfg.gateway_ws_url);
  if (typeof cfg.canonical_ws_chat === "boolean") setStudioCanonicalWsDefault(cfg.canonical_ws_chat);
  setStudioOperatorHostAvailable(Boolean(cfg.has_operator_host));
  const showBanner =
    surface !== "menu" &&
    surface !== "display" &&
    surface !== "floating" &&
    surface !== "canonical-chat";
  createRoot(document.getElementById("root")!).render(
    <>
      {surface === "canonical-chat" ? (
        <CanonicalChatSurface />
      ) : surface === "tui" ? (
        <RichTUI />
      ) : surface === "menu" ? (
        <Menu />
      ) : surface === "display" ? (
        <DisplayWindow />
      ) : surface === "floating" ? (
        <FloatingInput />
      ) : surface === "quick" ? (
        <App compact />
      ) : (
        <App body={cfg.runtime === "body" ? cfg as BodyConfig : undefined} />
      )}
      {showBanner ? <OfflineBanner /> : null}
    </>,
  );
}
boot();
