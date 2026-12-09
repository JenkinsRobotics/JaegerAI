import "./theme-order";
import "./app.css";
import type { Config as BodyConfig } from "./robot/agent";
import { RichTUI } from "./RichTUI";
import { createRoot } from "react-dom/client";
import { Menu } from "./Menu";
import { App } from "./App";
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
  registerServiceWorker();
  const cfg: Partial<BodyConfig> & { runtime?: string } = await fetch('/ui/config').then(r => r.ok ? r.json() : {}).catch(() => ({}));
  const surface = new URLSearchParams(location.search).get("surface");
  const showBanner = surface !== "menu" && surface !== "display" && surface !== "floating";
  createRoot(document.getElementById("root")!).render(
    <>
      {surface === "tui" ? (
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
