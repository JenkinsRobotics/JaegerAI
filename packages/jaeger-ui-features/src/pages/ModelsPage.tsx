import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cloud,
  Cpu,
  Download,
  FlaskConical,
  KeyRound,
  Layers,
  Play,
  RefreshCw,
  Search,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";
import { EmptyState, StatusBadge } from "./WorkspaceChrome";

export interface ModelRoutingState {
  primary?: string;
  background?: string;
  vision?: string;
  coding_model?: string;
  research_model?: string;
  fallback?: string;
  reasoning_effort?: string;
  routing_mode?: "primary_fallback" | "jev" | string;
  jev_decider_model?: string;
  jev_local_model?: string;
  jev_cloud_model?: string;
  jev_min_confidence?: number;
  jev_sensitive_local_only?: boolean;
}

export interface ModelPricingInfo {
  model_id: string;
  provider: string;
  input_per_mtok_usd: number;
  output_per_mtok_usd: number;
  cached_input_per_mtok_usd?: number;
  context_length: number;
  data_residency: string;
  pricing_source: string;
  est_cost_per_1k_turns_usd?: number;
}

export interface ModelCatalogEntry {
  id: string;
  provider?: string;
  runtime?: string;
  label?: string;
  size?: number | null;
  size_gb?: number | null;
  is_cloud?: boolean;
  pinned?: boolean;
  pricing?: ModelPricingInfo;
}

interface RunningModel {
  id: string;
  runtime?: string;
  size_gb: number;
  vram_gb: number;
  context_length?: number | null;
}

interface JevEngineLiveStats {
  engine?: string;
  model_name?: string;
  prompt_version?: string;
  load_ms?: number | null;
  calls?: number;
  median_ms?: number | null;
  last_ms?: number | null;
  last_mode?: string;
  cache_hits?: number;
  cache_misses?: number;
}

interface JevEngineStatus {
  llamacpp_available?: boolean;
  gguf_installed?: boolean;
  engine_ready?: boolean;
  gguf_path?: string | null;
  gguf_name?: string | null;
  gguf_size_mb?: number | null;
  release_version?: string;
  default_decider_id?: string;
  uses_ollama?: boolean;
  live_stats?: JevEngineLiveStats | null;
}

interface UpstreamReleaseInfo {
  ok?: boolean;
  current_version?: string;
  latest_version?: string;
  update_available?: boolean;
  release_name?: string;
  published_at?: string;
  release_url?: string;
}

interface OnDeviceCatalogItem {
  id: string;
  label: string;
  runtime: "mlx" | "gguf";
  provider: string;
  size_gb: number;
  min_ram_gb: number;
  tags: string[];
  description: string;
}

interface OnDeviceInfo {
  apple_silicon?: boolean;
  mlx_available?: boolean;
  gguf_available?: boolean;
  preferred_runtime?: string;
  installed_count?: number;
  installed_models?: ModelCatalogEntry[];
  catalog?: OnDeviceCatalogItem[];
}

interface ProviderStatus {
  id: string;
  name: string;
  kind: "local" | "cloud";
  description: string;
  docs_url?: string;
  configured: boolean;
  reachable?: boolean;
  has_api_key?: boolean;
  api_key_masked?: string;
  api_key_env?: string;
  base_url?: string;
  base_url_env?: string;
  default_base_url?: string;
  model_prefix?: string;
  local_model_count?: number;
}

interface CloudCatalogItem {
  id: string;
  provider: string;
  label: string;
  description?: string;
  pullable?: boolean;
  pinned?: boolean;
  installed?: boolean;
  provider_configured?: boolean;
  pricing?: ModelPricingInfo;
}

interface CookbookPayload {
  hardware?: {
    total_ram_gb?: number;
    available_ram_gb?: number;
    effective_model_ram_gb?: number;
    gpu_backend?: string;
  };
}

interface TelemetryPayload {
  summary?: {
    total_calls?: number;
    total_cost_usd?: number;
  };
}

interface JevDecisionPayload {
  ok?: boolean;
  chosen_model?: string;
  decider_model?: string;
  decision?: {
    target: string;
    confidence: number;
    reason: string;
    latency_ms: number;
    scorer_mode: string;
    error?: string;
  };
  engine_stats?: JevEngineLiveStats;
  error?: string;
}

interface RoundtableResult {
  responses?: Array<{
    name: string;
    display_name?: string;
    content: string;
    latency_ms: number;
    error?: string;
  }>;
  consensus?: string;
}

interface EvalCard {
  model_id: string;
  overall_score_pct: number;
  passed_checks?: number;
  total_checks?: number;
  flags?: Array<{ label: string; severity: string }>;
}

type ModelsSubTab = "overview" | "library" | "connections" | "compare";
const MODEL_SECTIONS = [
  { id: "overview", label: "Overview", icon: Sparkles },
  { id: "library", label: "Library", icon: Download },
  { id: "connections", label: "Connections", icon: KeyRound },
  { id: "compare", label: "Compare", icon: FlaskConical },
] as const;
type LibraryFilter = "recommended" | "on_device" | "cloud";
type CompareMode = "models" | "router";

const TEST_PRESETS = [
  {
    id: "reasoning",
    label: "Reasoning",
    prompt: "Compare SQLite WAL vs Postgres for a local-first desktop app in 5 crisp bullet points.",
  },
  {
    id: "coding",
    label: "Coding",
    prompt: "Write a clean Python function that retries an HTTP call with exponential backoff and jitter.",
  },
  {
    id: "quick",
    label: "Quick Summary",
    prompt: "Explain in 2 plain sentences why running AI on-device improves privacy and speed.",
  },
];

function fmtUsd(value: number | undefined | null): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n) || n === 0) return "$0.00";
  if (n < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

function friendlyModelName(m: ModelCatalogEntry): string {
  if (m.label && m.label !== m.id) return m.label;
  const raw = m.id.includes(":") ? m.id.split(":").slice(1).join(":") : m.id;
  const tail = raw.includes("/") ? raw.split("/").pop() || raw : raw;
  return tail
    .replace(/[-_](Q4_K_M|Q8_0|4bit|8bit)$/i, "")
    .replace(/:cloud$/i, "")
    .replace(/[-_]+/g, " ")
    .trim() || m.id;
}

function friendlyProviderTag(provider?: string): string {
  switch ((provider || "").toLowerCase()) {
    case "local_mlx":
      return "Apple Silicon MLX";
    case "local_gguf":
      return "On-Device GGUF";
    case "ollama":
    case "ollama_local":
      return "Ollama Local";
    case "ollama_cloud":
      return "Ollama Cloud";
    case "anthropic":
      return "Anthropic";
    case "openai":
      return "OpenAI";
    case "openrouter":
      return "OpenRouter";
    case "gemini":
      return "Gemini";
    default:
      return provider || "Model";
  }
}

export function ModelsPage({
  baseUrl,
  activeModel,
  models: initialModels,
  modelRouting,
  onModelsUpdated,
  onRoutingUpdated,
}: {
  baseUrl: string;
  activeModel: string;
  models: ModelCatalogEntry[];
  modelRouting: ModelRoutingState;
  onModelsUpdated?: (nextModels: ModelCatalogEntry[], nextActive?: string) => void;
  onRoutingUpdated?: (nextRouting: ModelRoutingState, nextActive?: string) => void;
}) {
  const [subTab, setSubTab] = useState<ModelsSubTab>("overview");
  const tabsId = useId();
  const [loading, setLoading] = useState(false);
  const catalogueRevision = useRef(0);
  const routingRevision = useRef(0);
  const routingPending = useRef(0);
  const routingWrites = useRef(Promise.resolve());
  const [savingRouting, setSavingRouting] = useState(false);
  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [sensitivityDraft, setSensitivityDraft] = useState<number>();
  const sensitivityTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const sensitivityRevision = useRef(0);
  const sensitivity = sensitivityDraft ?? modelRouting.jev_min_confidence ?? 0.5;

  useEffect(() => () => clearTimeout(sensitivityTimer.current), []);

  const [models, setModels] = useState<ModelCatalogEntry[]>(initialModels);
  const [runningModels, setRunningModels] = useState<RunningModel[]>([]);
  const [jevActive, setJevActive] = useState(false);
  const [jevEngine, setJevEngine] = useState<JevEngineStatus | null>(null);
  const [onDevice, setOnDevice] = useState<OnDeviceInfo | null>(null);
  const [jevInstalling, setJevInstalling] = useState(false);
  const [upstreamChecking, setUpstreamChecking] = useState(false);
  const [upstreamInfo, setUpstreamInfo] = useState<UpstreamReleaseInfo | null>(null);
  const [lastJevDecision, setLastJevDecision] = useState<JevDecisionPayload["decision"] | null>(null);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [cloudCatalog, setCloudCatalog] = useState<CloudCatalogItem[]>([]);
  const [cookbook, setCookbook] = useState<CookbookPayload>({});
  const [telemetry, setTelemetry] = useState<TelemetryPayload>({});

  // Library state
  const [libraryFilter, setLibraryFilter] = useState<LibraryFilter>("recommended");
  const [libraryQuery, setLibraryQuery] = useState("");
  const [showCustomAdd, setShowCustomAdd] = useState(false);
  const [customPullModel, setCustomPullModel] = useState("");
  const [customPullProvider, setCustomPullProvider] = useState("local_mlx");
  const [pullBusyId, setPullBusyId] = useState("");

  // Connections editor state
  const [providerDraft, setProviderDraft] = useState<{ id: string; apiKey: string; baseUrl: string }>();
  const [busyProviders, setBusyProviders] = useState<ReadonlySet<string>>(() => new Set());

  // Compare & Smart Auto Dry-Run state
  const [compareMode, setCompareMode] = useState<CompareMode>("models");
  const [selectedTestModels, setSelectedTestModels] = useState<string[]>([]);
  const [testPrompt, setTestPrompt] = useState(TEST_PRESETS[0].prompt);
  const [testConsensus, setTestConsensus] = useState(true);
  const [roundtableBusy, setRoundtableBusy] = useState(false);
  const [roundtableRes, setRoundtableRes] = useState<RoundtableResult | null>(null);
  const [evalBusy, setEvalBusy] = useState(false);
  const [evalCards, setEvalCards] = useState<EvalCard[]>([]);
  const [jevPrompt, setJevPrompt] = useState("Hey, summarize my notes from today into 3 bullet points.");
  const [jevSensitive, setJevSensitive] = useState(false);
  const [jevTesting, setJevTesting] = useState(false);
  const [jevTestResult, setJevTestResult] = useState<JevDecisionPayload | null>(null);

  useEffect(() => {
    if (initialModels.length && !models.length) {
      setModels(initialModels);
    }
  }, [initialModels, models.length]);

  const refreshAll = useCallback(async () => {
    const revision = ++catalogueRevision.current;
    const savedRouting = routingRevision.current;
    const read = (path: string) => fetch(`${baseUrl}${path}`, { signal: AbortSignal.timeout(8000) })
      .then(r => r.ok ? r.json() : null).catch(() => null);
    setLoading(true);
    setErrorMsg("");
    void read("/v1/models/providers").then((data) => {
      if (!data || revision !== catalogueRevision.current) return;
      setProviders(Array.isArray(data.providers) ? data.providers : []);
      setCloudCatalog(Array.isArray(data.cloud_catalog) ? data.cloud_catalog : []);
    });
    void read("/v1/models/cookbook?modality=all").then((data) => {
      if (data && revision === catalogueRevision.current) setCookbook(data);
    });
    void read("/v1/models/telemetry?window_days=7&live=false").then((data) => {
      if (data && revision === catalogueRevision.current) setTelemetry(data);
    });
    try {
      const mRes = await read("/v1/models");
      if (revision !== catalogueRevision.current) return;
      if (mRes) {
        const list: ModelCatalogEntry[] = Array.isArray(mRes.models) ? mRes.models : [];
        setModels(list);
        setRunningModels(Array.isArray(mRes.running_models) ? mRes.running_models : []);
        setJevEngine(mRes.jev_engine ?? null);
        setOnDevice(mRes.on_device ?? null);
        setLastJevDecision(mRes.last_jev_decision ?? null);
        const freshRouting = savedRouting === routingRevision.current && !routingPending.current;
        if (freshRouting) {
          setJevActive(Boolean(mRes.jev_active));
          if (mRes.routing) onRoutingUpdated?.(mRes.routing, mRes.active);
        }
        onModelsUpdated?.(list, freshRouting ? mRes.active : undefined);
        setSelectedTestModels((prev) => {
          if (prev.length) return prev;
          const picks = [
            mRes.active,
            mRes.routing?.jev_local_model,
            mRes.routing?.fallback,
            ...list.filter((x) => !x.is_cloud).map((x) => x.id),
          ].filter((x): x is string => Boolean(x));
          const uniq = Array.from(new Set(picks)).slice(0, 2);
          return uniq.length ? uniq : list.slice(0, 2).map((x) => x.id);
        });
      } else {
        setErrorMsg("Could not load models from Jaeger Gateway.");
      }
    } finally {
      if (revision === catalogueRevision.current) setLoading(false);
    }
  }, [baseUrl, onModelsUpdated, onRoutingUpdated]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const nativeLocalModels = useMemo(
    () => models.filter((m) => !m.is_cloud && (m.provider === "local_mlx" || m.provider === "local_gguf" || m.id.startsWith("mlx:") || m.id.startsWith("gguf:"))),
    [models]
  );
  const ollamaLocalModels = useMemo(
    () => models.filter((m) => !m.is_cloud && !nativeLocalModels.some((n) => n.id === m.id)),
    [models, nativeLocalModels]
  );
  const localModels = useMemo(() => [...nativeLocalModels, ...ollamaLocalModels], [nativeLocalModels, ollamaLocalModels]);
  const cloudModels = useMemo(() => models.filter((m) => m.is_cloud), [models]);
  const installedIds = useMemo(() => new Set(models.map((m) => m.id)), [models]);

  const saveRouting = (patch: Partial<ModelRoutingState>, successText?: string) => {
    routingRevision.current++;
    routingPending.current++;
    setSavingRouting(true);
    const write = routingWrites.current.then(async () => {
      setErrorMsg("");
      setNotice("");
      try {
        const res = await fetch(`${baseUrl}/v1/routing`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.ok === false) {
          setErrorMsg(data.error || "Could not save model settings.");
          return;
        }
        if (!data.routing || typeof data.routing !== "object" || Array.isArray(data.routing)) {
          setErrorMsg("Gateway could not confirm the routing settings.");
          return;
        }
        onRoutingUpdated?.(data.routing, data.active);
        if (typeof data.jev_active === "boolean") setJevActive(data.jev_active);
        if (Object.entries(patch).some(([key, value]) => (data.routing[key] ?? "") !== value)) {
          setErrorMsg("Gateway returned different routing settings than requested.");
        } else if (successText) {
          setNotice(successText);
        }
      } catch {
        setErrorMsg("Gateway unreachable while saving settings.");
      } finally {
        routingRevision.current++;
        if (--routingPending.current === 0) setSavingRouting(false);
      }
    });
    routingWrites.current = write;
    return write;
  };

  const commitSensitivity = (value: number, revision: number) => {
    clearTimeout(sensitivityTimer.current);
    sensitivityTimer.current = undefined;
    void saveRouting(
      { jev_min_confidence: value },
      `Sensitivity updated to ${Math.round(value * 100)}%.`,
    ).finally(() => {
      if (revision === sensitivityRevision.current) setSensitivityDraft(undefined);
    });
  };

  const changeSensitivity = (value: number) => {
    setSensitivityDraft(value);
    const revision = ++sensitivityRevision.current;
    clearTimeout(sensitivityTimer.current);
    sensitivityTimer.current = setTimeout(() => commitSensitivity(value, revision), 250);
  };

  const assignModel = async (
    modelId: string,
    role: "primary" | "fallback" | "jev_local_model" | "jev_cloud_model"
  ) => {
    const patch: Partial<ModelRoutingState> = { [role]: modelId };
    if (role === "jev_local_model" || role === "jev_cloud_model") {
      patch.routing_mode = "jev";
    }
    const labels: Record<typeof role, string> = {
      primary: `Now using ${modelId} as your Main Model.`,
      fallback: `Saved ${modelId} as your Offline Backup.`,
      jev_local_model: `Smart Auto will use ${modelId} for everyday on-device tasks.`,
      jev_cloud_model: `Smart Auto will use ${modelId} for deep cloud thinking.`,
    };
    await saveRouting(patch, labels[role]);
  };

  const handleInstallModel = async (modelId: string, provider: string, label?: string) => {
    const clean = modelId.trim();
    if (!clean || pullBusyId) return;
    setPullBusyId(clean);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/models/pull`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: clean, provider, label }),
      });
      const data = await res.json();
      if (!res.ok || data.ok === false) {
        setErrorMsg(data.error || `Could not download ${clean}.`);
      } else {
        setNotice(
          data.action === "registered_cloud_model"
            ? `Added ${label || clean} to your models.`
            : `Downloaded ${label || clean} — ready to use on this Mac.`
        );
        setCustomPullModel((current) => current.trim() === clean ? "" : current);
        await refreshAll();
      }
    } catch {
      setErrorMsg(`Connection lost while adding ${clean}.`);
    } finally {
      setPullBusyId("");
    }
  };

  const handleInstallJevEngine = async (variant: "q4_k_m" | "q8_0" = "q4_k_m") => {
    if (jevInstalling) return;
    setJevInstalling(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/models/jev/install`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ variant }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok || data?.ok === false) {
        setErrorMsg(data?.error || "Could not install built-in router.");
        return;
      }
      if (data?.ok !== true || data.variant !== variant || typeof data.filename !== "string" ||
          !data.filename.trim() || typeof data.sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(data.sha256) ||
          typeof data.status?.engine_ready !== "boolean") {
        setErrorMsg("Gateway did not confirm installation of the requested router.");
        return;
      }
      setJevEngine(data.status);
      const verified = data.already_installed
        ? `Verified built-in router (${data.filename}).`
        : `Installed ${data.filename} (SHA256 verified).`;
      if (!data.status.engine_ready) {
        setNotice(`${verified} The built-in router is unavailable.`);
      } else {
        setNotice(data.warmed === true ? `${verified} The router is warmed and ready.` : verified);
      }
    } catch {
      setErrorMsg("Gateway unreachable while installing built-in router.");
    } finally {
      setJevInstalling(false);
    }
  };

  const handleCheckUpstream = async () => {
    setUpstreamChecking(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/models/jev/upstream`);
      const data = await res.json();
      if (!res.ok || data.ok === false) {
        setErrorMsg(data.error || "Could not check upstream releases.");
      } else {
        setUpstreamInfo(data);
        setNotice(
          data.update_available
            ? `New upstream release ${data.latest_version} is available (currently on ${data.current_version}).`
            : `Up to date on ${data.current_version} (latest upstream release).`
        );
      }
    } catch {
      setErrorMsg("Could not reach GitHub releases.");
    } finally {
      setUpstreamChecking(false);
    }
  };

  const editProvider = (provider: ProviderStatus) => {
    setProviderDraft({ id: provider.id, apiKey: "", baseUrl: provider.base_url || provider.default_base_url || "" });
  };

  const handleSaveProvider = async (providerId: string, clearKey = false) => {
    const draft = providerDraft?.id === providerId ? providerDraft : undefined;
    setBusyProviders((current) => new Set(current).add(providerId));
    setErrorMsg("");
    setNotice("");
    try {
      const body: Record<string, unknown> = { clear_api_key: clearKey };
      if (!clearKey && draft) {
        if (draft.apiKey.trim()) body.api_key = draft.apiKey.trim();
        if (draft.baseUrl.trim()) body.base_url = draft.baseUrl.trim();
      }
      const res = await fetch(`${baseUrl}/v1/models/providers/${encodeURIComponent(providerId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || `Failed to save ${providerId}.`);
      } else {
        setNotice(clearKey ? `Disconnected ${providerId}.` : `Connected ${providerId} securely.`);
        setProviderDraft((current) => current === draft ? undefined : current);
        await refreshAll();
      }
    } catch {
      setErrorMsg(`Gateway unreachable while saving ${providerId}.`);
    } finally {
      setBusyProviders((current) => {
        const remaining = new Set(current);
        remaining.delete(providerId);
        return remaining;
      });
    }
  };

  const handleTestJev = async () => {
    setJevTesting(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/models/decide`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: jevPrompt,
          complexity: "auto",
          sensitive: jevSensitive,
          decider_model: modelRouting.jev_decider_model || undefined,
          local_model: modelRouting.jev_local_model || modelRouting.fallback || localModels[0]?.id || undefined,
          cloud_model: modelRouting.jev_cloud_model || modelRouting.primary || cloudModels[0]?.id || undefined,
          min_confidence: modelRouting.jev_min_confidence ?? 0.5,
        }),
      });
      const data = await res.json();
      setJevTestResult(data);
      if (data.engine_stats) {
        setJevEngine((prev) => (prev ? { ...prev, live_stats: data.engine_stats } : prev));
      }
      if (!res.ok) setErrorMsg(data.error || "Smart Auto test failed.");
    } catch {
      setErrorMsg("Gateway unreachable during Smart Auto test.");
    } finally {
      setJevTesting(false);
    }
  };

  const handleRunRoundtable = async () => {
    if (!selectedTestModels.length || !testPrompt.trim()) return;
    setRoundtableBusy(true);
    setErrorMsg("");
    setRoundtableRes(null);
    try {
      const res = await fetch(`${baseUrl}/v1/models/roundtable`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: testPrompt.trim(),
          models: selectedTestModels,
          blind: false,
          consensus: testConsensus && selectedTestModels.length > 1,
        }),
      });
      const data = await res.json();
      if (!res.ok) setErrorMsg(data.error || "Comparison failed.");
      else setRoundtableRes(data);
    } catch {
      setErrorMsg("Gateway unreachable during comparison.");
    } finally {
      setRoundtableBusy(false);
    }
  };

  const handleRunEval = async () => {
    if (!selectedTestModels.length) return;
    setEvalBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/models/eval`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ models: selectedTestModels, live: true }),
      });
      const data = await res.json();
      if (!res.ok) setErrorMsg(data.error || "Quality check failed.");
      else setEvalCards(Array.isArray(data.cards) ? data.cards : []);
    } catch {
      setErrorMsg("Gateway unreachable during quality check.");
    } finally {
      setEvalBusy(false);
    }
  };

  const toggleTestModel = (modelId: string) => {
    setSelectedTestModels((prev) =>
      prev.includes(modelId) ? prev.filter((x) => x !== modelId) : [...prev, modelId].slice(0, 4)
    );
  };

  const routingMode = modelRouting.routing_mode === "jev" ? "jev" : "primary_fallback";
  const ramLoadedGb = runningModels.reduce((sum, m) => sum + (m.vram_gb || m.size_gb || 0), 0);
  const ramBudgetGb = cookbook.hardware?.effective_model_ram_gb ?? cookbook.hardware?.total_ram_gb ?? 26;
  const totalSpend = telemetry.summary?.total_cost_usd ?? 0;

  // Library filtered items
  const onDeviceCatalog = useMemo(() => {
    const raw = onDevice?.catalog ?? [];
    const preferMlx = Boolean(onDevice?.mlx_available);
    const sorted = [...raw].sort((a, b) => {
      if (preferMlx && a.runtime !== b.runtime) return a.runtime === "mlx" ? -1 : 1;
      return a.size_gb - b.size_gb;
    });
    const q = libraryQuery.trim().toLowerCase();
    if (!q) return sorted;
    return sorted.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.description.toLowerCase().includes(q) ||
        item.tags.some((t) => t.toLowerCase().includes(q)) ||
        item.id.toLowerCase().includes(q)
    );
  }, [libraryQuery, onDevice]);

  const filteredCloudCatalog = useMemo(() => {
    const q = libraryQuery.trim().toLowerCase();
    if (!q) return cloudCatalog;
    return cloudCatalog.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.id.toLowerCase().includes(q) ||
        item.provider.toLowerCase().includes(q) ||
        (item.description || "").toLowerCase().includes(q)
    );
  }, [cloudCatalog, libraryQuery]);

  const activePillText =
    routingMode === "jev"
      ? jevActive
        ? "Smart Auto · Active"
        : "Smart Auto · Pick Models"
      : activeModel
        ? friendlyModelName({ id: activeModel })
        : "Single Model";

  const activeLocalChoice = modelRouting.jev_local_model || "";
  const activeCloudChoice = modelRouting.jev_cloud_model || "";

  return (
    <div className="jg-mh-page">
      {/* ── COMPACT LIQUID-GLASS HEADER ────────────────────────────────── */}
      <div className="jg-mh-header">
        <div className="jg-mh-header-left">
          <h1 className="jg-mh-title">Models</h1>
          <StatusBadge tone={routingMode === "jev" && jevActive ? "ok" : "accent"}>
            {activePillText}
          </StatusBadge>
        </div>
        <div className="jg-mh-header-right">
          <span className="jg-mh-stat-pill" title="Active on-device model memory">
            <Cpu size={13} aria-hidden="true" />
            <span>
              RAM <strong>{ramLoadedGb.toFixed(1)}</strong> / {Math.round(ramBudgetGb)} GB
            </span>
          </span>
          <span className="jg-mh-stat-pill" title="Cloud API spend over the last 7 days">
            <span>
              7d <strong>{fmtUsd(totalSpend)}</strong>
            </span>
          </span>
          <button
            type="button"
            className="jg-mh-icon-btn"
            aria-label="Refresh models"
            title="Refresh"
            disabled={loading}
            onClick={() => void refreshAll()}
          >
            <RefreshCw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* ── APPLE SEGMENTED CONTROL ────────────────────────────────────── */}
      <div className="jg-mh-tabs" role="tablist" aria-label="Models sections"
        onKeyDown={(event) => {
          const count = MODEL_SECTIONS.length;
          const current = MODEL_SECTIONS.findIndex((section) => section.id === subTab);
          const nextByKey: Record<string, number | undefined> = {
            ArrowLeft: (current + count - 1) % count,
            ArrowRight: (current + 1) % count,
            Home: 0,
            End: count - 1,
          };
          const next = nextByKey[event.key];
          if (typeof next !== "number") return;
          event.preventDefault();
          setSubTab(MODEL_SECTIONS[next].id);
          event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
        }}>
        {MODEL_SECTIONS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            id={`${tabsId}-${id}`}
            type="button"
            role="tab"
            aria-selected={subTab === id}
            aria-controls={`${tabsId}-panel`}
            tabIndex={subTab === id ? 0 : -1}
            className={`jg-mh-tab ${subTab === id ? "is-active" : ""}`}
            onClick={() => setSubTab(id)}
          >
            <Icon size={14} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </div>

      {(notice || errorMsg || savingRouting) && (
        <div className={`jg-mh-toast ${errorMsg ? "is-error" : "is-ok"}`} role="status">
          <span>{errorMsg || (savingRouting ? "Saving model settings…" : notice)}</span>
          <button
            type="button"
            className="jg-btn jg-btn-sm"
            onClick={() => {
              setNotice("");
              setErrorMsg("");
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="jg-mh-tab-panel" id={`${tabsId}-panel`} role="tabpanel" aria-labelledby={`${tabsId}-${subTab}`}>
      {/* ══════════════════════════════════════════════════════════════════
          TAB 1: OVERVIEW (ZERO-SCROLL, HUMAN-FIRST)
         ══════════════════════════════════════════════════════════════════ */}
      {subTab === "overview" && (
        <>
          <div className="jg-mh-mode-grid">
            <button
              type="button"
              className={`jg-mh-mode-card ${routingMode === "jev" ? "is-selected" : ""}`}
              aria-describedby={`${tabsId}-adaptive-description`}
              aria-pressed={routingMode === "jev"}
              onClick={() =>
                void saveRouting({ routing_mode: "jev" }, "Switched to Adaptive Auto-Routing (Local ↔ Cloud).")
              }
            >
              <span className="jg-mh-mode-icon">
                <Sparkles size={18} aria-hidden="true" />
              </span>
              <div className="jg-mh-mode-copy">
                <div className="jg-mh-mode-head">
                  <strong id={`${tabsId}-adaptive-name`}>Adaptive Auto-Routing (Local ↔ Cloud)</strong>
                  <StatusBadge tone={routingMode === "jev" ? "accent" : "default"}>
                    {routingMode === "jev" ? "Active" : "Privacy-First"}
                  </StatusBadge>
                </div>
                <p id={`${tabsId}-adaptive-description`}>
                  Classifies each message on-device (~60 ms) to keep private or simple turns on your Mac and send heavy tasks to Cloud. Local turns use ~8–14 GB RAM; Cloud turns answer in ~1–2 s.
                </p>
              </div>
            </button>

            <button
              type="button"
              className={`jg-mh-mode-card ${routingMode === "primary_fallback" ? "is-selected" : ""}`}
              aria-describedby={`${tabsId}-primary-description`}
              aria-pressed={routingMode === "primary_fallback"}
              onClick={() =>
                void saveRouting({ routing_mode: "primary_fallback" }, "Switched to Primary + Offline Backup.")
              }
            >
              <span className="jg-mh-mode-icon">
                <Layers size={18} aria-hidden="true" />
              </span>
              <div className="jg-mh-mode-copy">
                <div className="jg-mh-mode-head">
                  <strong id={`${tabsId}-primary-name`}>Primary + Offline Backup</strong>
                  <StatusBadge tone={routingMode === "primary_fallback" ? "accent" : "default"}>
                    {routingMode === "primary_fallback" ? "Active" : "Fastest"}
                  </StatusBadge>
                </div>
                <p id={`${tabsId}-primary-description`}>
                  Always runs your chosen Main Model (e.g. Cloud at ~1–2 s with 0 GB local VRAM for ComfyUI &amp; Voice), and fails over automatically to a local model if offline.
                </p>
              </div>
            </button>
          </div>

          {/* ── CONTEXTUAL PICKERS (ONLY FOR THE SELECTED MODE) ── */}
          {routingMode === "jev" ? (
            <div className="jg-mh-panel">
              <div className="jg-mh-picker-grid">
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Everyday (On-Device · Free &amp; Private)</span>
                  <select
                    className="jg-input"
                    aria-label="Everyday On-Device Model"
                    value={activeLocalChoice}
                    onChange={(e) =>
                      void saveRouting(
                        { jev_local_model: e.target.value },
                        `Everyday model set to ${e.target.value || "Auto"}.`
                      )
                    }
                  >
                    <option value="">Auto (pick best on-device model)</option>
                    {nativeLocalModels.length > 0 && (
                      <optgroup label="Built-in On-Device (No Ollama Needed)">
                        {nativeLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)} · {friendlyProviderTag(m.provider)}
                            {m.size_gb ? ` (${m.size_gb} GB)` : ""}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {ollamaLocalModels.length > 0 && (
                      <optgroup label="Ollama Local">
                        {ollamaLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)}
                            {m.size_gb ? ` (${m.size_gb} GB)` : ""}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                  <span className="jg-mh-field-hint">
                    Handles quick questions, summaries, and private messages.
                  </span>
                </label>

                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Deep Thinking (Cloud)</span>
                  <select
                    className="jg-input"
                    aria-label="Deep Thinking Cloud Model"
                    value={activeCloudChoice}
                    onChange={(e) =>
                      void saveRouting(
                        { jev_cloud_model: e.target.value },
                        `Deep Thinking model set to ${e.target.value || "Auto"}.`
                      )
                    }
                  >
                    <option value="">Auto (use main cloud model)</option>
                    {cloudModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {friendlyModelName(m)} · {friendlyProviderTag(m.provider)}
                      </option>
                    ))}
                  </select>
                  <span className="jg-mh-field-hint">
                    Steps in automatically for complex coding, research, and long plans.
                  </span>
                </label>
              </div>

              <div className="jg-mh-divider" />

              <label className="jg-mh-switch-row">
                <div className="jg-mh-switch-copy">
                  <strong>Keep private &amp; sensitive chats on this Mac</strong>
                  <span>Passwords, personal notes, and private data never get sent to the cloud.</span>
                </div>
                <span className="jg-mh-switch">
                  <input
                    type="checkbox"
                    checked={modelRouting.jev_sensitive_local_only !== false}
                    onChange={(e) =>
                      void saveRouting(
                        { jev_sensitive_local_only: e.target.checked },
                        e.target.checked
                          ? "Private chats will always stay on this Mac."
                          : "Disabled strict on-device privacy lock."
                      )
                    }
                  />
                  <span className="jg-mh-switch-track" aria-hidden="true" />
                </span>
              </label>
            </div>
          ) : (
            <div className="jg-mh-panel">
              <div className="jg-mh-picker-grid">
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Main Model</span>
                  <select
                    className="jg-input"
                    aria-label="Main Model"
                    value={modelRouting.primary || activeModel || ""}
                    onChange={(e) =>
                      void saveRouting({ primary: e.target.value }, `Main model set to ${e.target.value}.`)
                    }
                  >
                    <option value="">Default</option>
                    {nativeLocalModels.length > 0 && (
                      <optgroup label="Built-in On-Device (Free · No Ollama)">
                        {nativeLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)} · {friendlyProviderTag(m.provider)}
                            {m.size_gb ? ` (${m.size_gb} GB)` : ""}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {cloudModels.length > 0 && (
                      <optgroup label="Cloud Models">
                        {cloudModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)} · {friendlyProviderTag(m.provider)}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {ollamaLocalModels.length > 0 && (
                      <optgroup label="Ollama Local">
                        {ollamaLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)}
                            {m.size_gb ? ` (${m.size_gb} GB)` : ""}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                  <span className="jg-mh-field-hint">Used for every message you send in Chat.</span>
                </label>

                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Offline Backup (Optional)</span>
                  <select
                    className="jg-input"
                    aria-label="Offline Backup Model"
                    value={modelRouting.fallback ?? ""}
                    onChange={(e) =>
                      void saveRouting(
                        { fallback: e.target.value },
                        `Offline backup set to ${e.target.value || "None"}.`
                      )
                    }
                  >
                    <option value="">None</option>
                    {nativeLocalModels.length > 0 && (
                      <optgroup label="Built-in On-Device (No Ollama)">
                        {nativeLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)} · {friendlyProviderTag(m.provider)}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {ollamaLocalModels.length > 0 && (
                      <optgroup label="Ollama Local">
                        {ollamaLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            {friendlyModelName(m)}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                  <span className="jg-mh-field-hint">Automatically takes over if cloud is unreachable.</span>
                </label>
              </div>
            </div>
          )}

          {/* ── PER-TASK MODEL ROUTING (ALWAYS ACCESSIBLE) ── */}
          <div className="jg-mh-panel">
            <div className="jg-mh-grouped-row-main" style={{ marginBottom: 12 }}>
              <div className="jg-mh-grouped-row-copy">
                <strong>Per-Task Model Routing</strong>
                <span>
                  Assign specialized models for specific workloads while keeping your main chat fast. Leave any role on &ldquo;Same as Main&rdquo; to use your default router.
                </span>
              </div>
            </div>
            <div className="jg-mh-picker-grid">
              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Coding &amp; Debugging</span>
                <select
                  className="jg-input"
                  aria-label="Coding and Debugging Model"
                  value={modelRouting.coding_model ?? ""}
                  onChange={(e) =>
                    void saveRouting(
                      { coding_model: e.target.value },
                      `Coding model set to ${e.target.value || "Same as Main"}.`
                    )
                  }
                >
                  <option value="">Same as Main Model</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {friendlyModelName(m)} ({friendlyProviderTag(m.provider)})
                    </option>
                  ))}
                </select>
                <span className="jg-mh-field-hint">
                  Used for code edits, debugging, git, scripts, and build fixes.
                </span>
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Research &amp; Long Writing</span>
                <select
                  className="jg-input"
                  aria-label="Research and Deep Analysis Model"
                  value={modelRouting.research_model ?? ""}
                  onChange={(e) =>
                    void saveRouting(
                      { research_model: e.target.value },
                      `Research model set to ${e.target.value || "Same as Main"}.`
                    )
                  }
                >
                  <option value="">Same as Main Model</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {friendlyModelName(m)} ({friendlyProviderTag(m.provider)})
                    </option>
                  ))}
                </select>
                <span className="jg-mh-field-hint">
                  Used for deep research, audits, comparisons, and architecture plans.
                </span>
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Background Jobs &amp; Automations</span>
                <select
                  className="jg-input"
                  aria-label="Background and Automation Model"
                  value={modelRouting.background ?? ""}
                  onChange={(e) =>
                    void saveRouting(
                      { background: e.target.value },
                      `Background model set to ${e.target.value || "Same as Main"}.`
                    )
                  }
                >
                  <option value="">Same as Main Model</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {friendlyModelName(m)} ({friendlyProviderTag(m.provider)})
                    </option>
                  ))}
                </select>
                <span className="jg-mh-field-hint">
                  Fast model for composer suggestions, scheduled jobs, and subagents.
                </span>
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Vision &amp; Camera</span>
                <select
                  className="jg-input"
                  aria-label="Vision and Camera Model"
                  value={modelRouting.vision ?? ""}
                  onChange={(e) =>
                    void saveRouting({ vision: e.target.value }, `Vision model set to ${e.target.value || "Default"}.`)
                  }
                >
                  <option value="">Default (qwen3-vl:8b-instruct)</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {friendlyModelName(m)} ({friendlyProviderTag(m.provider)})
                    </option>
                  ))}
                </select>
                <span className="jg-mh-field-hint">
                  Inspects chat screenshots, attached photos, and live Droid camera frames.
                </span>
              </label>
            </div>
          </div>

          {/* ── COMPACT FOOTER BAR + ADVANCED DISCLOSURE ── */}
          <div className="jg-mh-footer-bar">
            <div className="jg-mh-engine-dot-row">
              <span className={`jg-mh-dot ${jevEngine?.engine_ready ? "is-ok" : "is-warn"}`} />
              <span>
                {jevEngine?.engine_ready ? (
                  <>
                    <strong>Built-in Adaptive Router Ready</strong> · on-device Metal classifier
                    {jevEngine.live_stats?.median_ms != null ? ` (${jevEngine.live_stats.median_ms} ms)` : ""} · No Ollama needed
                  </>
                ) : (
                  <>
                    <strong>Built-in Adaptive Router Not Installed</strong> · 590 MB one-time download
                  </>
                )}
              </span>
            </div>

            <div className="jg-models-row-actions">
              {!jevEngine?.engine_ready && (
                <button
                  type="button"
                  className="jg-btn jg-btn-primary jg-btn-sm"
                  disabled={jevInstalling}
                  onClick={() => void handleInstallJevEngine("q4_k_m")}
                >
                  <Download size={13} aria-hidden="true" />
                  <span>{jevInstalling ? "Installing…" : "Install Built-in Router"}</span>
                </button>
              )}
              <button
                type="button"
                className="jg-mh-disclosure-btn"
                aria-expanded={showAdvanced}
                onClick={() => setShowAdvanced((v) => !v)}
              >
                <SlidersHorizontal size={13} aria-hidden="true" />
                <span>Advanced</span>
                {showAdvanced ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
              </button>
            </div>
          </div>

          {showAdvanced && (
            <div className="jg-mh-advanced-drawer">
              <div className="jg-mh-picker-grid">
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Adaptive Router Classifier</span>
                  <select
                    className="jg-input"
                    aria-label="Adaptive Router Classifier"
                    value={modelRouting.jev_decider_model ?? ""}
                    onChange={(e) =>
                      void saveRouting(
                        { jev_decider_model: e.target.value },
                        `Adaptive classifier set to ${e.target.value || "Built-in Metal Classifier"}.`
                      )
                    }
                  >
                    <option value="">Built-in Metal Classifier (Recommended)</option>
                    <option value="builtin:jevos">Strict Built-in Only (never call Ollama)</option>
                    {ollamaLocalModels.length > 0 && (
                      <optgroup label="Optional Ollama Fallback">
                        {ollamaLocalModels.map((m) => (
                          <option key={m.id} value={m.id}>
                            Ollama: {m.id}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                </label>

                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">
                    Cloud Escalation Sensitivity: {Math.round(sensitivity * 100)}%
                  </span>
                  <input
                    type="range"
                    aria-label="Cloud Escalation Sensitivity"
                    aria-valuetext={`${Math.round(sensitivity * 100)}%`}
                    aria-describedby={`${tabsId}-sensitivity-description`}
                    min={0.1}
                    max={0.95}
                    step={0.05}
                    value={sensitivity}
                    onChange={(e) => changeSensitivity(e.currentTarget.valueAsNumber)}
                    onBlur={() => {
                      if (sensitivityDraft !== undefined && sensitivityTimer.current !== undefined) {
                        commitSensitivity(sensitivityDraft, sensitivityRevision.current);
                      }
                    }}
                  />
                  <span className="jg-mh-field-hint" id={`${tabsId}-sensitivity-description`}>
                    Lower keeps more chats on-device; higher escalates to cloud sooner.
                  </span>
                </label>

                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Background &amp; Automation Model</span>
                  <select
                    className="jg-input"
                    aria-label="Background Model"
                    value={modelRouting.background ?? ""}
                    onChange={(e) =>
                      void saveRouting(
                        { background: e.target.value },
                        `Background model set to ${e.target.value || "Same as main"}.`
                      )
                    }
                  >
                    <option value="">Same as Main Model</option>
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {friendlyModelName(m)} ({friendlyProviderTag(m.provider)})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Vision &amp; Camera Model</span>
                  <select
                    className="jg-input"
                    aria-label="Vision Model"
                    value={modelRouting.vision ?? ""}
                    onChange={(e) =>
                      void saveRouting({ vision: e.target.value }, `Vision model set to ${e.target.value}.`)
                    }
                  >
                    <option value="">Default (qwen3-vl:8b-instruct)</option>
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {friendlyModelName(m)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="jg-mh-divider" />

              <div className="jg-mh-grouped-row-main">
                <div className="jg-mh-grouped-row-copy">
                  <strong>On-Device Classifier Weights</strong>
                  <span>
                    {upstreamInfo
                      ? upstreamInfo.update_available
                        ? `Update available: ${upstreamInfo.latest_version} (currently ${upstreamInfo.current_version})`
                        : `Up to date (${upstreamInfo.latest_version})`
                      : lastJevDecision
                        ? `Last route: ${lastJevDecision.target.toUpperCase()} (${Math.round(lastJevDecision.confidence * 100)}% conf · ${lastJevDecision.latency_ms} ms)`
                        : "MIT open weights verified via SHA256 · runs in-process on Metal."}
                  </span>
                </div>
                <div className="jg-models-row-actions">
                  <button
                    type="button"
                    className="jg-btn jg-btn-sm"
                    disabled={jevInstalling}
                    onClick={() => void handleInstallJevEngine("q4_k_m")}
                  >
                    {jevInstalling ? "Working…" : "Verify Fast (4-bit)"}
                  </button>
                  <button
                    type="button"
                    className="jg-btn jg-btn-sm"
                    disabled={jevInstalling}
                    onClick={() => void handleInstallJevEngine("q8_0")}
                  >
                    Install High-Precision (8-bit)
                  </button>
                  <button
                    type="button"
                    className="jg-btn jg-btn-sm"
                    disabled={upstreamChecking}
                    onClick={() => void handleCheckUpstream()}
                  >
                    {upstreamChecking ? "Checking…" : "Check Upstream Releases"}
                  </button>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 2: LIBRARY (APP STORE STYLE — MLX & GGUF FIRST, ZERO OLLAMA)
         ══════════════════════════════════════════════════════════════════ */}
      {subTab === "library" && (
        <>
          <div className="jg-mh-filter-bar">
            <div className="jg-mh-pill-group" role="group" aria-label="Library filter">
              {(
                [
                  { id: "recommended", label: "Recommended", count: undefined },
                  { id: "on_device", label: "On-Device · Free", count: localModels.length },
                  { id: "cloud", label: "Cloud", count: cloudModels.length },
                ] as const
              ).map((f) => (
                <button
                  key={f.id}
                  type="button"
                  className={`jg-mh-filter-pill ${libraryFilter === f.id ? "is-active" : ""}`}
                  aria-label={f.label}
                  aria-description={f.count === undefined ? undefined : `${f.count} ready`}
                  aria-pressed={libraryFilter === f.id}
                  onClick={() => setLibraryFilter(f.id)}
                >
                  {f.label}{f.count === undefined ? "" : ` (${f.count} ready)`}
                </button>
              ))}
            </div>

            <div className="jg-models-row-actions">
              <div style={{ position: "relative", display: "inline-flex", alignItems: "center" }}>
                <Search
                  size={13}
                  aria-hidden="true"
                  style={{ position: "absolute", left: 10, opacity: 0.6, pointerEvents: "none" }}
                />
                <input
                  className="jg-input"
                  style={{ paddingLeft: 28, width: 200 }}
                  value={libraryQuery}
                  onChange={(e) => setLibraryQuery(e.target.value)}
                  placeholder="Search models…"
                  aria-label="Search models"
                />
              </div>
              <button
                type="button"
                className="jg-btn jg-btn-sm"
                onClick={() => setShowCustomAdd((v) => !v)}
              >
                {showCustomAdd ? "Close Custom" : "+ Custom ID"}
              </button>
            </div>
          </div>

          {showCustomAdd && (
            <div className="jg-mh-panel">
              <div className="jg-inline-form">
                <select
                  className="jg-input jg-select-compact"
                  aria-label="Custom model runtime"
                  value={customPullProvider}
                  onChange={(e) => setCustomPullProvider(e.target.value)}
                >
                  <option value="local_mlx">Apple Silicon MLX (No Ollama)</option>
                  <option value="anthropic">Anthropic</option>
                  <option value="openai">OpenAI</option>
                  <option value="openrouter">OpenRouter</option>
                  <option value="gemini">Google Gemini</option>
                  <option value="ollama">Ollama (Optional)</option>
                </select>
                <input
                  className="jg-input"
                  aria-label="Custom model ID"
                  value={customPullModel}
                  onChange={(e) => setCustomPullModel(e.target.value)}
                  placeholder={
                    customPullProvider === "local_mlx"
                      ? "e.g. mlx-community/Qwen3-8B-4bit"
                      : customPullProvider === "openrouter"
                        ? "e.g. anthropic/claude-sonnet-4"
                        : "Enter model ID"
                  }
                />
                <button
                  type="button"
                  className="jg-btn jg-btn-primary"
                  disabled={!customPullModel.trim() || Boolean(pullBusyId)}
                  onClick={() => void handleInstallModel(customPullModel, customPullProvider)}
                >
                  <Download size={14} aria-hidden="true" />
                  <span>{pullBusyId ? "Working…" : "Add"}</span>
                </button>
              </div>
            </div>
          )}

          {/* ── ON-DEVICE (MLX + GGUF, ZERO OLLAMA) ── */}
          {(libraryFilter === "recommended" || libraryFilter === "on_device") && (
            <div className="jg-mh-panel">
              <div className="jg-mh-grouped-row-main">
                <div className="jg-mh-grouped-row-copy">
                  <strong>On-Device Models · Free &amp; Private</strong>
                  <span>
                    {onDevice?.mlx_available
                      ? "Apple Silicon MLX & universal GGUF run directly inside Jaeger — no Ollama app needed."
                      : "In-process GGUF runs directly inside Jaeger — no external daemon required."}
                  </span>
                </div>
                <StatusBadge tone="ok">
                  {onDevice?.mlx_available ? "Apple Silicon MLX Ready" : "In-Process GGUF Ready"}
                </StatusBadge>
              </div>

              <div className="jg-mh-store-grid">
                {onDeviceCatalog.map((item) => {
                  const isReady = installedIds.has(item.id);
                  const fitsMac = item.min_ram_gb <= ramBudgetGb;
                  return (
                    <div key={item.id} className="jg-mh-store-card">
                      <div>
                        <div className="jg-mh-store-card-head">
                          <strong>{item.label}</strong>
                          <StatusBadge tone={isReady ? "ok" : item.runtime === "mlx" ? "accent" : "default"}>
                            {isReady ? "Ready" : item.runtime === "mlx" ? "MLX" : "GGUF"}
                          </StatusBadge>
                        </div>
                        <p style={{ marginTop: 6 }}>{item.description}</p>
                      </div>

                      <div className="jg-mh-store-card-foot">
                        <span className="jg-models-meta-line">
                          <span>{item.size_gb} GB</span>
                          <span>·</span>
                          <span>{fitsMac ? "Fits your Mac" : `${item.min_ram_gb} GB RAM`}</span>
                        </span>
                        <div className="jg-models-row-actions">
                          {isReady ? (
                            <>
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Use Everyday: ${item.label}`}
                                onClick={() => void assignModel(item.id, "jev_local_model")}
                              >
                                Use Everyday
                              </button>
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Set Main: ${item.label}`}
                                onClick={() => void assignModel(item.id, "primary")}
                              >
                                Set Main
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="jg-btn jg-btn-primary jg-btn-sm"
                              aria-label={`${pullBusyId === item.id ? "Downloading" : "Get"} ${item.label}`}
                              disabled={Boolean(pullBusyId)}
                              onClick={() => void handleInstallModel(item.id, item.provider, item.label)}
                            >
                              <Download size={13} aria-hidden="true" />
                              <span>{pullBusyId === item.id ? "Downloading…" : "Get"}</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              {ollamaLocalModels.length > 0 && libraryFilter === "on_device" && (
                <>
                  <div className="jg-mh-divider" />
                  <div className="jg-mh-grouped-row-copy">
                    <strong>Also Detected from Ollama ({ollamaLocalModels.length})</strong>
                    <span>Optional local models already on your Mac.</span>
                  </div>
                  <div className="jg-mh-store-grid">
                    {ollamaLocalModels
                      .filter(
                        (m) =>
                          !libraryQuery.trim() ||
                          m.id.toLowerCase().includes(libraryQuery.trim().toLowerCase())
                      )
                      .map((m) => (
                        <div key={m.id} className="jg-mh-store-card">
                          <div className="jg-mh-store-card-head">
                            <strong>{friendlyModelName(m)}</strong>
                            <StatusBadge tone="default">Ollama</StatusBadge>
                          </div>
                          <div className="jg-mh-store-card-foot">
                            <span className="jg-models-meta-line">
                              {m.size_gb ? `${m.size_gb} GB` : "Local"}
                            </span>
                            <div className="jg-models-row-actions">
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Use Everyday: ${friendlyModelName(m)}`}
                                onClick={() => void assignModel(m.id, "jev_local_model")}
                              >
                                Use Everyday
                              </button>
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Set Main: ${friendlyModelName(m)}`}
                                onClick={() => void assignModel(m.id, "primary")}
                              >
                                Set Main
                              </button>
                            </div>
                          </div>
                        </div>
                      ))}
                  </div>
                </>
              )}
            </div>
          )}

          {/* ── CLOUD MODELS ── */}
          {(libraryFilter === "recommended" || libraryFilter === "cloud") && (
            <div className="jg-mh-panel">
              <div className="jg-mh-grouped-row-main">
                <div className="jg-mh-grouped-row-copy">
                  <strong>Cloud Models · Deep Thinking</strong>
                  <span>Connect an API key in Connections to unlock frontier cloud models.</span>
                </div>
              </div>

              <div className="jg-mh-store-grid">
                {(libraryFilter === "recommended"
                  ? filteredCloudCatalog.slice(0, 6)
                  : filteredCloudCatalog
                ).map((cm) => {
                  const isReady = Boolean(cm.installed || cm.pinned || installedIds.has(cm.id));
                  const est1k = cm.pricing?.est_cost_per_1k_turns_usd;
                  return (
                    <div key={cm.id} className="jg-mh-store-card">
                      <div>
                        <div className="jg-mh-store-card-head">
                          <strong>{cm.label}</strong>
                          <StatusBadge tone={isReady ? "ok" : cm.provider_configured ? "accent" : "default"}>
                            {isReady ? "Ready" : friendlyProviderTag(cm.provider)}
                          </StatusBadge>
                        </div>
                        {cm.description && <p style={{ marginTop: 6 }}>{cm.description}</p>}
                      </div>

                      <div className="jg-mh-store-card-foot">
                        <span className="jg-models-meta-line">
                          <span>{friendlyProviderTag(cm.provider)}</span>
                          {est1k != null && est1k > 0 && (
                            <>
                              <span>·</span>
                              <span>~{fmtUsd(est1k)} / 1k turns</span>
                            </>
                          )}
                        </span>
                        <div className="jg-models-row-actions">
                          {isReady ? (
                            <>
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Deep Thinking: ${cm.label}`}
                                onClick={() => void assignModel(cm.id, "jev_cloud_model")}
                              >
                                Deep Thinking
                              </button>
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                aria-label={`Set Main: ${cm.label}`}
                                onClick={() => void assignModel(cm.id, "primary")}
                              >
                                Set Main
                              </button>
                            </>
                          ) : cm.provider_configured ? (
                            <button
                              type="button"
                              className="jg-btn jg-btn-primary jg-btn-sm"
                              aria-label={`${pullBusyId === cm.id ? "Adding" : "Add"} ${cm.label}`}
                              disabled={Boolean(pullBusyId)}
                              onClick={() => void handleInstallModel(cm.id, cm.provider, cm.label)}
                            >
                              {pullBusyId === cm.id ? "Adding…" : "Add"}
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="jg-btn jg-btn-sm"
                              aria-label={`Connect provider for ${cm.label}`}
                              onClick={() => {
                                setSubTab("connections");
                                const provider = providers.find((entry) => entry.id === cm.provider);
                                if (provider) editProvider(provider);
                              }}
                            >
                              Connect
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 3: CONNECTIONS (iOS SETTINGS GROUPED LIST)
         ══════════════════════════════════════════════════════════════════ */}
      {subTab === "connections" && (
        <>
          <div className="jg-mh-grouped-list">
            <div className="jg-mh-grouped-row">
              <div className="jg-mh-grouped-row-main">
                <div className="jg-mh-grouped-row-copy">
                  <div className="jg-models-title-row">
                    <span className="jg-mh-dot is-ok" />
                    <strong>Built-in On-Device Engine</strong>
                    <StatusBadge tone="ok">Always Free · Private</StatusBadge>
                  </div>
                  <span>
                    {onDevice?.mlx_available
                      ? `Apple Silicon Metal (MLX + GGUF) · ${nativeLocalModels.length} on-device chat models + ${jevEngine?.engine_ready ? "jevos-v5 router ready" : "router available"}. Zero Ollama app required.`
                      : `In-process GGUF engine · ${nativeLocalModels.length} on-device chat models ready.`}
                  </span>
                </div>
                <button
                  type="button"
                  className="jg-btn jg-btn-sm"
                  onClick={() => setSubTab("library")}
                >
                  Browse Models
                </button>
              </div>
            </div>

            {providers.map((p) => {
              const draft = providerDraft?.id === p.id ? providerDraft : undefined;
              const isOllama = p.id === "ollama";
              return (
                <div key={p.id} className="jg-mh-grouped-row">
                  <div className="jg-mh-grouped-row-main">
                    <div className="jg-mh-grouped-row-copy">
                      <div className="jg-models-title-row">
                        <span className={`jg-mh-dot ${p.configured ? "is-ok" : ""}`} />
                        <strong>{isOllama ? "Ollama (Optional)" : p.name}</strong>
                        <StatusBadge tone={p.configured ? "ok" : "default"}>
                          {p.configured
                            ? isOllama
                              ? `Connected (${p.local_model_count ?? 0})`
                              : "Connected"
                            : "Not Set Up"}
                        </StatusBadge>
                      </div>
                      <span>
                        {p.has_api_key && p.api_key_masked
                          ? `Key saved (${p.api_key_masked})`
                          : p.description}
                      </span>
                    </div>

                    <div className="jg-models-row-actions">
                      {p.has_api_key && (
                        <button
                          type="button"
                          className="jg-btn jg-btn-sm"
                          disabled={busyProviders.has(p.id)}
                          onClick={() => void handleSaveProvider(p.id, true)}
                          title="Remove saved API key"
                        >
                          <Trash2 size={13} aria-hidden="true" />
                        </button>
                      )}
                      <button
                        type="button"
                        className="jg-btn jg-btn-sm"
                        onClick={() => {
                          if (draft) setProviderDraft(undefined);
                          else editProvider(p);
                        }}
                      >
                        {draft ? "Cancel" : p.configured ? "Edit" : "Set Up"}
                      </button>
                    </div>
                  </div>

                  {draft && (
                    <div className="jg-mh-picker-grid" style={{ paddingTop: 6 }}>
                      {p.api_key_env && (
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">API Key</span>
                          <input
                            type="password"
                            className="jg-input"
                            value={draft.apiKey}
                            onChange={(e) => setProviderDraft({ ...draft, apiKey: e.target.value })}
                            placeholder={p.has_api_key ? "Enter new key to replace…" : "Paste your API key"}
                            autoComplete="off"
                          />
                        </label>
                      )}
                      {p.base_url_env && (
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Endpoint URL (Optional)</span>
                          <input
                            type="text"
                            className="jg-input"
                            value={draft.baseUrl}
                            onChange={(e) => setProviderDraft({ ...draft, baseUrl: e.target.value })}
                            placeholder={p.default_base_url}
                          />
                        </label>
                      )}
                      <div className="jg-models-row-actions" style={{ gridColumn: "1 / -1" }}>
                        <button
                          type="button"
                          className="jg-btn jg-btn-primary jg-btn-sm"
                          disabled={busyProviders.has(p.id)}
                          onClick={() => void handleSaveProvider(p.id, false)}
                        >
                          <CheckCircle2 size={13} aria-hidden="true" />
                          <span>{busyProviders.has(p.id) ? "Saving…" : "Save Connection"}</span>
                        </button>
                        <span className="jg-mh-field-hint">
                          Stored locally in ~/.jaeger/secrets.env (chmod 0600) — never in git.
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 4: COMPARE (SIDE-BY-SIDE + SMART AUTO DRY-RUN)
         ══════════════════════════════════════════════════════════════════ */}
      {subTab === "compare" && (
        <>
          <div className="jg-mh-pill-group">
            <button
              type="button"
              className={`jg-mh-filter-pill ${compareMode === "models" ? "is-active" : ""}`}
              onClick={() => setCompareMode("models")}
            >
              Compare Models Side-by-Side
            </button>
            <button
              type="button"
              className={`jg-mh-filter-pill ${compareMode === "router" ? "is-active" : ""}`}
              onClick={() => setCompareMode("router")}
            >
              Test Smart Auto Router
            </button>
          </div>

          {compareMode === "router" ? (
            <div className="jg-mh-panel">
              <div className="jg-mh-grouped-row-copy">
                <strong>Try a Prompt on Smart Auto</strong>
                <span>
                  See in ~40 ms whether Jaeger keeps a message on this Mac or sends it to the cloud.
                </span>
              </div>
              <textarea
                className="jg-input"
                rows={2}
                value={jevPrompt}
                onChange={(e) => setJevPrompt(e.target.value)}
                placeholder="Type any sample message…"
              />
              <div className="jg-mh-grouped-row-main">
                <label className="jg-mh-switch-row" style={{ gap: 10 }}>
                  <span className="jg-mh-switch">
                    <input
                      type="checkbox"
                      checked={jevSensitive}
                      onChange={(e) => setJevSensitive(e.target.checked)}
                    />
                    <span className="jg-mh-switch-track" aria-hidden="true" />
                  </span>
                  <span style={{ fontSize: "0.82rem" }}>Mark as Private / Sensitive</span>
                </label>

                <button
                  type="button"
                  className="jg-btn jg-btn-primary"
                  disabled={jevTesting || !jevPrompt.trim()}
                  onClick={() => void handleTestJev()}
                >
                  <Zap size={14} aria-hidden="true" />
                  <span>{jevTesting ? "Checking…" : "Test Route"}</span>
                </button>
              </div>

              {jevTestResult?.decision && (
                <div className="jg-mh-footer-bar">
                  <div className="jg-mh-grouped-row-copy">
                    <strong>
                      {jevTestResult.decision.target === "local" ? "Stays On-Device" : "Uses Cloud"} →{" "}
                      {jevTestResult.chosen_model
                        ? friendlyModelName({ id: jevTestResult.chosen_model })
                        : "(pick a model in Overview)"}
                    </strong>
                    <span>{jevTestResult.decision.reason}</span>
                  </div>
                  <div className="jg-models-row-actions">
                    <StatusBadge tone={jevTestResult.decision.target === "local" ? "ok" : "accent"}>
                      {jevTestResult.decision.target === "local" ? "On-Device" : "Cloud"}
                    </StatusBadge>
                    <StatusBadge>{Math.round(jevTestResult.decision.confidence * 100)}% sure</StatusBadge>
                    <StatusBadge tone={jevTestResult.decision.latency_ms < 100 ? "ok" : "warn"}>
                      {jevTestResult.decision.latency_ms} ms
                    </StatusBadge>
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="jg-mh-panel">
              <div className="jg-mh-grouped-row-main">
                <div className="jg-mh-grouped-row-copy">
                  <strong>Pick 2–4 Models to Compare</strong>
                  <span>Run one prompt across them to compare speed and answer quality.</span>
                </div>
                <StatusBadge>{selectedTestModels.length} selected</StatusBadge>
              </div>

              <div className="jg-models-chip-grid">
                {models.slice(0, 16).map((m) => {
                  const chosen = selectedTestModels.includes(m.id);
                  return (
                    <button
                      key={m.id}
                      type="button"
                      className={`jg-models-chip ${chosen ? "is-selected" : ""}`}
                      onClick={() => toggleTestModel(m.id)}
                    >
                      <span className="jg-models-chip-name">
                        {m.is_cloud ? <Cloud size={12} aria-hidden="true" /> : <Cpu size={12} aria-hidden="true" />}
                        <strong>{friendlyModelName(m)}</strong>
                      </span>
                      <span className="jg-mh-field-hint">{friendlyProviderTag(m.provider)}</span>
                    </button>
                  );
                })}
              </div>

              <div className="jg-mh-pill-group">
                {TEST_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    className="jg-btn jg-btn-sm"
                    onClick={() => setTestPrompt(preset.prompt)}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>

              <textarea
                className="jg-input"
                rows={2}
                value={testPrompt}
                onChange={(e) => setTestPrompt(e.target.value)}
                placeholder="Write a prompt to compare…"
              />

              <div className="jg-mh-grouped-row-main">
                <label className="jg-mh-switch-row" style={{ gap: 10 }}>
                  <span className="jg-mh-switch">
                    <input
                      type="checkbox"
                      checked={testConsensus}
                      onChange={(e) => setTestConsensus(e.target.checked)}
                    />
                    <span className="jg-mh-switch-track" aria-hidden="true" />
                  </span>
                  <span style={{ fontSize: "0.82rem" }}>Summarize consensus</span>
                </label>

                <div className="jg-models-row-actions">
                  <button
                    type="button"
                    className="jg-btn"
                    disabled={evalBusy || !selectedTestModels.length}
                    onClick={() => void handleRunEval()}
                  >
                    <Shield size={14} aria-hidden="true" />
                    <span>{evalBusy ? "Checking…" : "Quality Check"}</span>
                  </button>
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary"
                    disabled={roundtableBusy || !selectedTestModels.length || !testPrompt.trim()}
                    onClick={() => void handleRunRoundtable()}
                  >
                    <Play size={14} aria-hidden="true" />
                    <span>{roundtableBusy ? "Comparing…" : "Compare"}</span>
                  </button>
                </div>
              </div>

              {roundtableRes?.responses && roundtableRes.responses.length > 0 && (
                <div className="jg-mh-store-grid">
                  {roundtableRes.responses.map((resp, idx) => (
                    <div key={`${resp.name}-${idx}`} className="jg-mh-store-card">
                      <div className="jg-mh-store-card-head">
                        <strong>{resp.display_name || resp.name}</strong>
                        <StatusBadge tone={resp.error ? "warn" : "ok"}>
                          {resp.error ? "Error" : `${resp.latency_ms} ms`}
                        </StatusBadge>
                      </div>
                      <pre className="jg-models-pre">{resp.error || resp.content || "(empty response)"}</pre>
                    </div>
                  ))}
                </div>
              )}

              {roundtableRes?.consensus && (
                <div className="jg-mh-advanced-drawer">
                  <strong>Consensus Summary</strong>
                  <pre className="jg-models-pre">{roundtableRes.consensus}</pre>
                </div>
              )}

              {evalCards.length > 0 && (
                <div className="jg-mh-store-grid">
                  {evalCards.map((card) => (
                    <div key={card.model_id} className="jg-mh-store-card">
                      <div className="jg-mh-store-card-head">
                        <strong>{friendlyModelName({ id: card.model_id })}</strong>
                        <StatusBadge tone={card.overall_score_pct >= 80 ? "ok" : "warn"}>
                          {card.overall_score_pct}%
                        </StatusBadge>
                      </div>
                      <span className="jg-mh-field-hint">
                        Passed {card.passed_checks ?? 0}/{card.total_checks ?? 0} quality &amp; safety checks
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {!models.length && (
                <EmptyState
                  title="No models available yet"
                  description="Download a free on-device model in Library or connect a cloud provider in Connections."
                />
              )}
            </div>
          )}
        </>
      )}
      </div>
    </div>
  );
}
