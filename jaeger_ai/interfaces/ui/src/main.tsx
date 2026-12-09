import "@jaeger/ui-kit/tokens.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { JaegerApp } from "@jaeger/ui-features";
import { ErrorBoundary } from "@jaeger/ui-kit";
import "./foundation.css";
if (new URLSearchParams(location.search).has("foundation")) document.documentElement.dataset.foundation = "true";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary label="Jaeger">
      <JaegerApp baseUrl={new URLSearchParams(location.search).has("nexus") ? "/workspace-api" : ""} />
    </ErrorBoundary>
  </StrictMode>,
);
