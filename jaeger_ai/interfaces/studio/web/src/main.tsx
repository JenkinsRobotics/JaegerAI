import "./theme-order";
import "./app.css";
import type { Config as BodyConfig } from "./robot/agent";
import { RichTUI } from "./RichTUI";
import { createRoot } from "react-dom/client";
import { Menu } from "./Menu";
import { App } from "./App";
import { DisplayWindow } from "./DisplayWindow";
import { FloatingInput } from "./floating/FloatingInput";
import "./mac-controls.css";
import "./conversation-window.css";
import "./nexus-look.css";
import "./settings/preferences.css";
import "./product/responsive.css";

// The desktop app's windows draw under the macOS title bar: the shell leaves room for the window's buttons.
if (new URLSearchParams(location.search).get("titlebar") === "inset") document.documentElement.classList.add("nx-inset");

async function boot() {
const cfg: Partial<BodyConfig> & { runtime?: string } = await fetch('/ui/config').then(r => r.ok ? r.json() : {}).catch(() => ({}));
createRoot(document.getElementById("root")!).render(
  new URLSearchParams(location.search).get("surface") === "tui" ? (
    <RichTUI />
  ) : new URLSearchParams(location.search).get("surface") === "menu" ? (
    <Menu />
  ) : new URLSearchParams(location.search).get("surface") === "display" ? (
    <DisplayWindow />
  ) : new URLSearchParams(location.search).get("surface") === "floating" ? (
    <FloatingInput />
  ) : new URLSearchParams(location.search).get("surface") === "quick" ? (
    <App compact />
  ) : (
    <App body={cfg.runtime === "body" ? cfg as BodyConfig : undefined} />
  ),
);

}
boot();
