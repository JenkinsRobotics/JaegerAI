import { lazy, Suspense, type ReactNode } from "react";
import { StudioTimeline } from "@jaeger/ui-kit";
import type { WorkspaceView } from "./AppRouter";
import type { EpisodeRow } from "./SessionControllersTypes";
import type { useWorkspaceState } from "./WorkspaceStateController";

const OfficeWorkspace = lazy(() => import("@jaeger/ui-office").then((m) => ({ default: m.OfficeWorkspace })));
const ResearchPage = lazy(() => import("./ResearchPage").then((m) => ({ default: m.ResearchPage })));
const ToolsPage = lazy(() => import("./ToolsPage").then((m) => ({ default: m.ToolsPage })));
const TasksPage = lazy(() => import("./pages/TasksPage").then((m) => ({ default: m.TasksPage })));
const YouTubePage = lazy(() => import("./pages/YouTubePage").then((m) => ({ default: m.YouTubePage })));
const MediaPage = lazy(() => import("./pages/MediaPage").then((m) => ({ default: m.MediaPage })));
const IntegrationsPage = lazy(() => import("./pages/IntegrationsPage").then((m) => ({ default: m.IntegrationsPage })));
const SkillsPage = lazy(() => import("./pages/SkillsPage").then((m) => ({ default: m.SkillsPage })));
const GoalsPage = lazy(() => import("./pages/GoalsPage").then((m) => ({ default: m.GoalsPage })));
const MemoryPage = lazy(() => import("./pages/MemoryPage").then((m) => ({ default: m.MemoryPage })));
export const ModelsPageLazy = lazy(() => import("./pages/ModelsPage").then((m) => ({ default: m.ModelsPage })));
const CharactersPage = lazy(() => import("./pages/CharactersPage").then((m) => ({ default: m.CharactersPage })));
const FeedPage = lazy(() => import("./pages/FeedPage").then((m) => ({ default: m.FeedPage })));
const CreatorPage = lazy(() => import("./pages/CreatorPage").then((m) => ({ default: m.CreatorPage })));

export function WorkspaceDestinationView({
  baseUrl,
  dest,
  foundation = false,
  ws,
  modelPanel,
  settingsNode,
  setDest,
  onOpenBrowser,
}: {
  baseUrl: string;
  dest: WorkspaceView;
  foundation?: boolean;
  ws: ReturnType<typeof useWorkspaceState>;
  modelPanel: ReactNode;
  settingsNode: ReactNode;
  setDest: (view: WorkspaceView) => void;
  onOpenBrowser?: (url: string) => void;
}) {
  return (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading…</div>}>
      {dest === "characters" && (
        <div className="jg-content">
          <CharactersPage
            baseUrl={baseUrl}
            models={ws.models}
            onOpenOffice={() => setDest("office")}
            onActiveCharacterChanged={(id) => ws.setIdentity((p) => ({ ...p, active_character_id: id }))}
          />
        </div>
      )}
      {dest === "feed" && (
        <FeedPage baseUrl={baseUrl} onPromotedToCreator={() => void ws.refreshEpisodes()} onOpenBrowser={onOpenBrowser} />
      )}
      {dest === "creator" && (
        <CreatorPage baseUrl={baseUrl} episodes={ws.episodes} mediaArchive={ws.mediaArchive} onEpisodeSaved={ws.upsertEpisode} />
      )}
      {dest === "research" && <ResearchPage baseUrl={baseUrl} />}
      {dest === "tasks" && <TasksPage baseUrl={baseUrl} workflows={ws.workflows} onWorkflowsChange={ws.setWorkflows} />}
      {dest === "youtube" && (
        <YouTubePage baseUrl={baseUrl} episodes={ws.episodes} onEpisodesChange={(n) => ws.setEpisodes(n as EpisodeRow[])} />
      )}
      {dest === "studio" && (
        <div className="jg-content jg-workspace-page">
          <StudioTimeline
            projectTitle={ws.episodes[0] ? `YouTube Studio · ${ws.episodes[0].title}` : "Media Studio"}
            clips={ws.episodes[0]?.timeline_clips ?? []}
            dryRunBusy={ws.dryRunBusy}
            onDryRun={ws.runDrySimulation}
          />
          {(ws.dryRunResult || ws.dryRunError) && (
            <div className="jg-card jg-glass-card" role={ws.dryRunError ? "alert" : "status"}>
              {ws.dryRunError || (
                <>
                  <strong>Safe-Mode Dry-Run Result:</strong> <span className="jg-muted">{ws.dryRunResult}</span>
                </>
              )}
            </div>
          )}
        </div>
      )}
      {dest === "media" && <MediaPage items={ws.mediaArchive} />}
      {dest === "office" && (
        <OfficeWorkspace
          baseUrl={baseUrl}
          showFloorplan={!foundation}
          onOpenChat={() => setDest("chat")}
          onOpenWorkflows={() => setDest("tasks")}
          onOpenDroid={() => setDest("droid")}
        />
      )}
      {dest === "tools" && <ToolsPage baseUrl={baseUrl} />}
      {dest === "skills" && <SkillsPage skills={ws.skills} />}
      {dest === "integrations" && (
        <IntegrationsPage baseUrl={baseUrl} servers={ws.mcpServers} onServersChange={ws.setMcpServers} />
      )}
      {dest === "goals" && <GoalsPage baseUrl={baseUrl} goals={ws.goals} onGoalsChange={ws.setGoals} />}
      {dest === "memory" && (
        <MemoryPage
          baseUrl={baseUrl}
          learning={ws.learning}
          facts={ws.facts}
          onLearningChange={ws.setLearning}
          onFactsChange={ws.setFacts}
        />
      )}
      {dest === "settings" && settingsNode}
      {dest === "models" && modelPanel}
    </Suspense>
  );
}
