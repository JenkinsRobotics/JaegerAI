import "@jaeger/ui-kit/tokens.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { JaegerApp } from "@jaeger/ui-features";
import "./foundation.css";
if (new URLSearchParams(location.search).has("foundation")) document.documentElement.dataset.foundation = "true";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <JaegerApp baseUrl={new URLSearchParams(location.search).has("nexus") ? "/workspace-api" : ""} />
  </StrictMode>,
);
