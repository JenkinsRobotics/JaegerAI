import { useCallback, useEffect, useRef, useState } from "react";
import type { ModelCatalogEntry, ModelRoutingState } from "./pages/ModelsPage";
import type {
  EpisodeRow,
  FactRow,
  GoalRow,
  IdentitySnapshot,
  LearningRow,
  McpServerRow,
  MediaArchiveRow,
  SkillRow,
  WorkflowRow,
} from "./SessionControllersTypes";
import { fetchJsonSafe } from "./SystemControllers";

export type WorkspaceDataDest =
  | "chat"
  | "office"
  | "tasks"
  | "goals"
  | "feed"
  | "creator"
  | "youtube"
  | "studio"
  | "media"
  | "research"
  | "memory"
  | "tools"
  | "skills"
  | "integrations"
  | "models"
  | "characters"
  | "droid"
  | "settings";

export function useWorkspaceState({
  baseUrl,
  dest,
  rightSidebarOpen = false,
  onDroidRefresh,
  onAwakeningRequired,
}: {
  baseUrl: string;
  dest: WorkspaceDataDest;
  rightSidebarOpen?: boolean;
  onDroidRefresh?: (devices: Record<string, unknown>) => void;
  onAwakeningRequired?: (droidAvailable: boolean) => void;
}) {
  const [skills, setSkills] = useState<SkillRow[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerRow[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowRow[]>([]);
  const [episodes, setEpisodes] = useState<EpisodeRow[]>([]);
  const episodeReadRevision = useRef(0);
  const refreshEpisodes = useCallback(() => {
    const rev = ++episodeReadRevision.current;
    return fetchJsonSafe(`${baseUrl}/v1/youtube/episodes`).then((d) => {
      if (rev === episodeReadRevision.current && d.ok === true && Array.isArray(d.episodes)) {
        setEpisodes(d.episodes);
      }
    });
  }, [baseUrl]);

  const [dryRunResult, setDryRunResult] = useState("");
  const [dryRunError, setDryRunError] = useState("");
  const [dryRunBusy, setDryRunBusy] = useState(false);
  const [learning, setLearning] = useState<LearningRow[]>([]);
  const [goals, setGoals] = useState<GoalRow[]>([]);
  const [facts, setFacts] = useState<FactRow[]>([]);
  const [mediaArchive, setMediaArchive] = useState<MediaArchiveRow[]>([]);
  const [models, setModels] = useState<ModelCatalogEntry[]>([]);
  const [activeModel, setActiveModel] = useState("");
  const [modelRouting, setModelRouting] = useState<ModelRoutingState>({});
  const modelRoutingRevision = useRef(0);

  const updateModels = useCallback((next: ModelCatalogEntry[], active?: string) => {
    setModels(next);
    if (active) setActiveModel(active);
  }, []);

  const updateModelRouting = useCallback((next: ModelRoutingState, active?: string) => {
    modelRoutingRevision.current++;
    setModelRouting(next);
    if (active) setActiveModel(active);
  }, []);

  const [onboardingDroidAvailable, setOnboardingDroidAvailable] = useState(false);
  const [identity, setIdentity] = useState<IdentitySnapshot>({});
  const [identityLoaded, setIdentityLoaded] = useState(false);
  const [idAiName, setIdAiName] = useState("");
  const [idOwnerName, setIdOwnerName] = useState("");
  const [idSavedMsg, setIdSavedMsg] = useState("");
  const [pickerError, setPickerError] = useState("");
  const [pickerBusy, setPickerBusy] = useState(false);

  const onDroidRefreshRef = useRef(onDroidRefresh);
  onDroidRefreshRef.current = onDroidRefresh;
  const onAwakeningRef = useRef(onAwakeningRequired);
  onAwakeningRef.current = onAwakeningRequired;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    if (dest === "skills") {
      void fetchJsonSafe(`${baseUrl}/v1/skills`, signal).then((d) => {
        if (!signal.aborted) setSkills(d.skills ?? []);
      });
    } else if (dest === "integrations") {
      void fetchJsonSafe(`${baseUrl}/v1/mcp/servers`, signal).then((d) => {
        if (!signal.aborted) setMcpServers(d.servers ?? []);
      });
    } else if (dest === "tasks") {
      void fetchJsonSafe(`${baseUrl}/v1/workflows`, signal).then((d) => {
        if (!signal.aborted) setWorkflows(d.workflows ?? []);
      });
    } else if (dest === "creator" || dest === "youtube" || dest === "studio") {
      void refreshEpisodes();
      void fetchJsonSafe(`${baseUrl}/v1/media/archive`, signal).then((d) => {
        if (!signal.aborted) setMediaArchive(d.items ?? []);
      });
    } else if (dest === "media") {
      void fetchJsonSafe(`${baseUrl}/v1/media/archive`, signal).then((d) => {
        if (!signal.aborted) setMediaArchive(d.items ?? []);
      });
    } else if (dest === "memory") {
      void fetchJsonSafe(`${baseUrl}/v1/memory/facts`, signal).then((d) => {
        if (!signal.aborted) setFacts(d.facts ?? []);
      });
      void fetchJsonSafe(`${baseUrl}/v1/memory/learning`, signal).then((d) => {
        if (!signal.aborted) setLearning(d.entries ?? []);
      });
    } else if (dest === "goals") {
      void fetchJsonSafe(`${baseUrl}/v1/memory/goals`, signal).then((d) => {
        if (!signal.aborted) setGoals(d.goals ?? []);
      });
    } else if (dest === "settings" || dest === "characters" || dest === "models") {
      const rev = modelRoutingRevision.current;
      void fetchJsonSafe(`${baseUrl}/v1/models`, signal).then((d) => {
        if (signal.aborted || rev !== modelRoutingRevision.current) return;
        setModels(d.models ?? []);
        if (d.routing) updateModelRouting(d.routing, d.active);
        else if (d.active) setActiveModel(d.active);
      });
    } else if (dest === "droid") {
      void fetchJsonSafe(`${baseUrl}/v1/droid/devices?refresh=1`, signal).then((d) => {
        if (!signal.aborted && d.devices) onDroidRefreshRef.current?.(d.devices);
      });
    }
    return () => controller.abort();
  }, [dest, baseUrl, refreshEpisodes, updateModelRouting]);

  useEffect(() => {
    const rev = modelRoutingRevision.current;
    void fetchJsonSafe(`${baseUrl}/v1/identity`).then((d) => {
      if (d.identity) {
        setIdentity(d.identity);
        setIdAiName(d.identity.ai_name ?? "Jaeger");
        setIdOwnerName(d.identity.owner_name ?? "Owner");
        setIdentityLoaded(true);
      }
    });
    void fetchJsonSafe(`${baseUrl}/v1/onboarding/status`).then((d) => {
      if (d.model_routing && rev === modelRoutingRevision.current) updateModelRouting(d.model_routing);
      if (typeof d.droid_available === "boolean") setOnboardingDroidAvailable(d.droid_available);
      if (d.completed === false) onAwakeningRef.current?.(Boolean(d.droid_available));
    });
  }, [baseUrl, updateModelRouting]);

  useEffect(() => {
    if (!rightSidebarOpen) return;
    void fetchJsonSafe(`${baseUrl}/v1/workflows`).then((d) => {
      if (Array.isArray(d.workflows)) setWorkflows(d.workflows);
    });
  }, [rightSidebarOpen, baseUrl]);

  const loadPicker = useCallback(async () => {
    const rev = modelRoutingRevision.current;
    setPickerError("");
    try {
      const response = await fetch(`${baseUrl}/v1/models`);
      if (!response.ok) throw Error("Could not load models");
      const data = await response.json();
      if (rev !== modelRoutingRevision.current) return;
      setModels(data.models ?? []);
      if (data.active) setActiveModel(data.active);
      if (data.routing) setModelRouting(data.routing);
    } catch {
      if (rev === modelRoutingRevision.current) setPickerError("Could not load models. Reopen to retry.");
    }
  }, [baseUrl]);

  const pickModelOrEffort = useCallback(
    async (value: string, kind: "model" | "effort"): Promise<boolean> => {
      setPickerBusy(true);
      setPickerError("");
      try {
        const response = await fetch(`${baseUrl}${kind === "model" ? "/v1/models/select" : "/v1/models/routing"}`, {
          method: kind === "model" ? "POST" : "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(kind === "model" ? { model: value } : { reasoning_effort: value }),
        });
        const data = await response.json();
        const confirmed =
          kind === "model"
            ? typeof data.active === "string" &&
              Boolean(data.active.trim()) &&
              (data.active === value || data.routing?.primary === value)
            : data.routing?.reasoning_effort === value;
        if (!response.ok || !data.ok || !confirmed) {
          throw Error(data.error || "The Gateway could not save this selection.");
        }
        updateModelRouting(data.routing, data.active);
        return true;
      } catch (error) {
        setPickerError(error instanceof Error ? error.message : "Could not save selection.");
        return false;
      } finally {
        setPickerBusy(false);
      }
    },
    [baseUrl, updateModelRouting],
  );

  const upsertEpisode = useCallback(
    (ep: unknown) => {
      const r = ep as EpisodeRow;
      setEpisodes((c) => (c.some((i) => i.episode_id === r.episode_id) ? c.map((i) => (i.episode_id === r.episode_id ? r : i)) : [r, ...c]));
      void refreshEpisodes();
    },
    [refreshEpisodes],
  );

  const runDrySimulation = useCallback(async () => {
    if (dryRunBusy) return;
    setDryRunBusy(true);
    setDryRunResult("");
    setDryRunError("");
    try {
      const res = await fetch(`${baseUrl}/v1/workflows/dry-run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: "YouTube Episode Launch Pipeline",
          steps: [
            { id: "s1", name: "Playlist Research", action: "youtube_research", read_only: true },
            { id: "s2", name: "Script Draft", action: "write_script", read_only: true },
            { id: "s3", name: "Kokoro MLX Voiceover", action: "tts_render", read_only: true },
            { id: "s4", name: "Publish to YouTube", action: "youtube_publish", side_effect: true },
          ],
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok || data?.ok !== true || data.dry_run?.estimated_ok !== true || !(Number(data.dry_run?.total_side_effect_steps) > 0)) {
        throw new Error(data?.error || "Gateway did not confirm the workflow simulation.");
      }
      setDryRunResult(
        `Dry-Run OK: ${data.dry_run.total_steps} steps simulated, ${data.dry_run.total_side_effect_steps} side-effect step(s) safely intercepted.`,
      );
    } catch (e) {
      setDryRunError(e instanceof Error ? e.message : "Gateway did not confirm the workflow simulation.");
    } finally {
      setDryRunBusy(false);
    }
  }, [baseUrl, dryRunBusy]);

  return {
    skills,
    mcpServers,
    setMcpServers,
    workflows,
    setWorkflows,
    episodes,
    setEpisodes,
    refreshEpisodes,
    upsertEpisode,
    dryRunResult,
    dryRunError,
    dryRunBusy,
    runDrySimulation,
    learning,
    setLearning,
    goals,
    setGoals,
    facts,
    setFacts,
    mediaArchive,
    models,
    setModels,
    activeModel,
    setActiveModel,
    modelRouting,
    setModelRouting,
    updateModels,
    updateModelRouting,
    onboardingDroidAvailable,
    identity,
    setIdentity,
    identityLoaded,
    idAiName,
    setIdAiName,
    idOwnerName,
    setIdOwnerName,
    idSavedMsg,
    setIdSavedMsg,
    pickerError,
    pickerBusy,
    loadPicker,
    pickModelOrEffort,
  };
}
