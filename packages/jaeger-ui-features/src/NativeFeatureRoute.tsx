import { lazy, Suspense, useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { LiveStageView } from "@jaeger/ui-avatar";
import { readPreference, savePreference, type WorkspaceView } from "./AppRouter";
import { uploadAvatar } from "./avatarUpload";
import { AwakeningWizard } from "./AwakeningWizard";
import { SettingsPageHost } from "./SettingsModalHost";
import { fetchJsonSafe, useSystemAndDroidControllers } from "./SystemControllers";
import { useSetting } from "./userPreferences";
import { ModelsPageLazy, WorkspaceDestinationView } from "./WorkspaceDestinationView";
import { useWorkspaceState, type WorkspaceDataDest } from "./WorkspaceStateController";
import "./unifiedShell.css";

const JaegerApp = lazy(() => import("./JaegerApp").then((m) => ({ default: m.JaegerApp })));
const LiveOfficeView = lazy(() => import("./LiveOfficeView").then((m) => ({ default: m.LiveOfficeView })));
const WorkView = lazy(() => import("./WorkView").then((m) => ({ default: m.WorkView })));
const LogsView = lazy(() => import("./LogsView").then((m) => ({ default: m.LogsView })));

const PAGE_TO_DEST: Partial<Record<string, WorkspaceDataDest>> = {
  "ai-roster": "office",
  "ai-agents": "characters",
  "ai-work": "tasks",
  "ai-goals": "goals",
  "ai-research": "research",
  "ai-feed": "feed",
  "ai-creator": "creator",
  "ai-youtube": "youtube",
  "ai-studio": "studio",
  "ai-media": "media",
  "ai-memory": "memory",
  "ai-models": "models",
  "ai-tools": "tools",
  "ai-skills": "skills",
  "ai-integrations": "integrations",
  "ai-droid": "droid",
  "ai-settings": "settings",
};

const DEST_TO_PRODUCT_PAGE: Partial<Record<WorkspaceView, string>> = {
  chat: "ai-chat",
  office: "ai-roster",
  characters: "ai-agents",
  tasks: "ai-work",
  goals: "ai-goals",
  research: "ai-research",
  feed: "ai-feed",
  creator: "ai-creator",
  youtube: "ai-youtube",
  studio: "ai-studio",
  media: "ai-media",
  memory: "ai-memory",
  models: "ai-models",
  tools: "ai-tools",
  skills: "ai-skills",
  integrations: "ai-integrations",
  droid: "ai-droid",
  settings: "ai-settings",
};

async function postDroidOnboardingAction(baseUrl: string, action: "wake" | "sleep"): Promise<boolean> {
  try {
    const r = await fetch(`${baseUrl}/v1/droid/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "ui_operator" }),
    });
    const d = await r.json().catch(() => ({}));
    return r.ok && d.ok !== false;
  } catch {
    return false;
  }
}

function SettingsFeatureHost({
  baseUrl,
  session,
  ws,
  setAwakeningOpen,
  onNavigate,
  onManageTasks,
}: {
  baseUrl: string;
  session: string;
  ws: ReturnType<typeof useWorkspaceState>;
  setAwakeningOpen: Dispatch<SetStateAction<boolean>>;
  onNavigate: (page: string) => void;
  onManageTasks: () => void;
}) {
  const sys = useSystemAndDroidControllers({ baseUrl, isEmbeddedNonChat: true, isDroidView: false });
  const [activeSessionId, setActiveSessionId] = useState(session);
  const [mode, setMode] = useSetting("mode");
  const [, setBackground] = useSetting("background");
  const [, setForeground] = useSetting("foreground");
  const [systemDark, setSystemDark] = useState(() =>
    typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)").matches : true,
  );
  const [avatarUploadBusy, setAvatarUploadBusy] = useState(false);
  const [avatarUploadMsg, setAvatarUploadMsg] = useState("");
  const liveCogMode = sys.resources.estop_active ? "estop" : sys.cognition.mode || "observing";

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemDark(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  const resolvedTheme = mode === "System" ? (systemDark ? "dark" : "light") : mode.toLowerCase();

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
  }, [resolvedTheme]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function verifySession() {
      try {
        const openRes = await fetch(`${baseUrl}/v1/chat/session`, { method: "POST", signal });
        if (!openRes.ok || signal.aborted) return;
        const openData = (await openRes.json().catch(() => null)) as { session?: { session_id?: string } } | null;
        const nextId = openData?.session?.session_id;
        if (!nextId || signal.aborted) return;
        setActiveSessionId(nextId);
        const msgRes = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(nextId)}/messages?page=latest`, { signal });
        if (msgRes.status === 404 && !signal.aborted) {
          const retryRes = await fetch(`${baseUrl}/v1/chat/session`, { method: "POST", signal });
          if (!retryRes.ok || signal.aborted) return;
          const retryData = (await retryRes.json().catch(() => null)) as { session?: { session_id?: string } } | null;
          const refreshedId = retryData?.session?.session_id;
          if (refreshedId && !signal.aborted) setActiveSessionId(refreshedId);
        }
      } catch {
        /* ignore aborted or unavailable session probe */
      }
    }
    void verifySession();
    return () => controller.abort();
  }, [baseUrl]);

  const setAppearanceMode = (next: string) => {
    setMode(next);
    setBackground("");
    setForeground("");
    const nextResolved = next === "System" ? (systemDark ? "dark" : "light") : next.toLowerCase();
    document.documentElement.dataset.theme = nextResolved;
    try {
      localStorage.setItem("jaeger.theme", nextResolved);
    } catch {
      /* ignore storage errors */
    }
    window.dispatchEvent(new CustomEvent("jaeger-ai-theme-change", { detail: { mode: next, theme: nextResolved } }));
  };

  const modelPanel = (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading models…</div>}>
      <ModelsPageLazy
        baseUrl={baseUrl}
        models={ws.models}
        activeModel={ws.activeModel}
        modelRouting={ws.modelRouting}
        onModelsUpdated={ws.updateModels}
        onRoutingUpdated={ws.updateModelRouting}
      />
    </Suspense>
  );

  return (
    <>
      {Object.entries(sys.resourceFeedback).map(
        ([key, fb]) =>
          fb && (
            <p key={key} className="jg-status-banner" role={fb.error ? "alert" : "status"}>
              {fb.text}
            </p>
          ),
      )}
      <SettingsPageHost
        baseUrl={baseUrl}
        activeSessionId={activeSessionId}
        mode={mode}
        theme={resolvedTheme}
        setAppearanceMode={setAppearanceMode}
        resources={sys.resources}
        liveCogMode={liveCogMode}
        estopBusy={sys.estopBusy}
        idleLifeBusy={sys.idleLifeBusy}
        toggleEstop={sys.toggleEstop}
        toggleIdleLife={sys.toggleIdleLife}
        identity={ws.identity}
        setIdentity={ws.setIdentity}
        idAiName={ws.idAiName}
        setIdAiName={ws.setIdAiName}
        idOwnerName={ws.idOwnerName}
        setIdOwnerName={ws.setIdOwnerName}
        idSavedMsg={ws.idSavedMsg}
        setIdSavedMsg={ws.setIdSavedMsg}
        setAwakeningOpen={setAwakeningOpen}
        avatarUploadBusy={avatarUploadBusy}
        avatarUploadMsg={avatarUploadMsg}
        handleAvatarUpload={async (file) => {
          setAvatarUploadBusy(true);
          setAvatarUploadMsg("Uploading...");
          try {
            const { asset } = await uploadAvatar(baseUrl, file);
            setAvatarUploadMsg(`Loaded ${asset.name} (${asset.format.toUpperCase()})`);
          } catch (err) {
            setAvatarUploadMsg(`Error: ${err instanceof Error ? err.message : "Avatar upload failed."}`);
          } finally {
            setAvatarUploadBusy(false);
          }
        }}
        triggerAvatarVisemeTest={async () => {
          await fetch(`${baseUrl}/v1/avatars/jaeger/visemes?text=${encodeURIComponent("Hello! Jaeger is online.")}`);
        }}
        modelPanel={modelPanel}
        setDest={(view) => onNavigate(DEST_TO_PRODUCT_PAGE[view] || "ai-chat")}
        onManageTasks={onManageTasks}
      />
    </>
  );
}

export interface NativeFeatureRouteProps {
  page: string;
  theme?: string;
  session?: string;
  workspaceBaseUrl?: string;
  apiBase?: string;
  experienceBase?: string;
  onNavigate: (page: string, draft?: string) => void;
  onOpenBrowser?: (url: string) => void;
}

export function NativeFeatureRoute({
  page,
  session = "nexus-main",
  workspaceBaseUrl = "/workspace-api",
  apiBase = "",
  experienceBase = "/experience",
  onNavigate,
  onOpenBrowser,
}: NativeFeatureRouteProps) {
  const dest = PAGE_TO_DEST[page] ?? "chat";
  const isWorkspaceDataPage = page in PAGE_TO_DEST && page !== "ai-droid";
  const [awakeningOpen, setAwakeningOpen] = useState(false);

  const ws = useWorkspaceState({
    baseUrl: workspaceBaseUrl,
    dest: isWorkspaceDataPage ? dest : "chat",
    onAwakeningRequired: () => {
      if (isWorkspaceDataPage && readPreference("jaeger.onboarding.dismissed") !== "1") {
        setAwakeningOpen(true);
      }
    },
  });

  useEffect(() => {
    if (!awakeningOpen || ws.models.length > 0) return;
    void fetchJsonSafe(`${workspaceBaseUrl}/v1/models`).then((d) => {
      if (Array.isArray(d.models)) ws.setModels(d.models);
      if (d.active) ws.setActiveModel(d.active);
      if (d.routing) ws.setModelRouting(d.routing);
    });
  }, [awakeningOpen, ws.models.length, workspaceBaseUrl]);

  if (page === "ai-office") {
    return (
      <LiveOfficeView
        baseUrl={apiBase}
        onOpenChat={() => onNavigate("chat")}
        onOpenWork={() => onNavigate("ai-assignments")}
        onOpenLogs={() => onNavigate("ai-logs")}
      />
    );
  }
  if (page === "ai-assignments") {
    return (
      <WorkView
        baseUrl={apiBase}
        session={session}
        jobSession={session}
        onJump={() => onNavigate("chat")}
        onCoachDraft={(draft) => onNavigate("chat", draft)}
      />
    );
  }
  if (page === "ai-logs") {
    return <LogsView baseUrl={apiBase} onOpenOfficeWork={() => onNavigate("ai-assignments")} />;
  }
  if (page === "ai-live") {
    return (
      <LiveStageView
        experienceBase={experienceBase}
        apiBase={apiBase}
        session={session}
        onOpenBrowser={onOpenBrowser}
      />
    );
  }
  if (page === "ai-chat") {
    return <JaegerApp baseUrl={workspaceBaseUrl} initialView="chat" syncUrl={false} />;
  }
  if (page === "ai-droid") {
    return <JaegerApp baseUrl={workspaceBaseUrl} initialView="droid" syncUrl={false} />;
  }

  const modelPanel = (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading models…</div>}>
      <ModelsPageLazy
        baseUrl={workspaceBaseUrl}
        models={ws.models}
        activeModel={ws.activeModel}
        modelRouting={ws.modelRouting}
        onModelsUpdated={ws.updateModels}
        onRoutingUpdated={ws.updateModelRouting}
      />
    </Suspense>
  );

  return (
    <div
      className="jg-ushell__main"
      data-testid="jaeger-modular-app"
      data-left-open="false"
      style={{ height: "100%", overflow: "auto" }}
    >
      <AwakeningWizard
        baseUrl={workspaceBaseUrl}
        open={awakeningOpen}
        initialOwnerName={ws.identity.owner_name}
        initialAiName={ws.identity.ai_name}
        initialMission={ws.identity.mission}
        models={ws.models}
        initialRouting={ws.modelRouting}
        droidAvailable={ws.onboardingDroidAvailable}
        onWakeDroid={() => postDroidOnboardingAction(workspaceBaseUrl, "wake")}
        onSleepDroid={() => postDroidOnboardingAction(workspaceBaseUrl, "sleep")}
        onComplete={(data) => {
          if (data.identity) {
            ws.setIdentity(data.identity);
            ws.setIdAiName(data.identity.ai_name ?? "Jaeger");
            ws.setIdOwnerName(data.identity.owner_name ?? "Owner");
          }
          if (data.model_routing) ws.setModelRouting(data.model_routing);
          setAwakeningOpen(false);
        }}
        onDismiss={() => {
          savePreference("jaeger.onboarding.dismissed", "1");
          setAwakeningOpen(false);
        }}
      />
      <WorkspaceDestinationView
        baseUrl={workspaceBaseUrl}
        dest={dest}
        foundation={true}
        ws={ws}
        modelPanel={modelPanel}
        onOpenBrowser={onOpenBrowser}
        setDest={(view) => onNavigate(DEST_TO_PRODUCT_PAGE[view] || "ai-chat")}
        settingsNode={
          <SettingsFeatureHost
            baseUrl={workspaceBaseUrl}
            session={session}
            ws={ws}
            setAwakeningOpen={setAwakeningOpen}
            onNavigate={(nextPage) => onNavigate(nextPage)}
            onManageTasks={() => onNavigate("tasks")}
          />
        }
      />
    </div>
  );
}
