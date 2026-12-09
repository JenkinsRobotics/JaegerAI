import {
  ArrowUp,
  Bot,
  Brain,
  Building2,
  Clapperboard,
  Compass,
  Cpu,
  FileText,
  Film,
  MessageSquare,
  Mic,
  Plus,
  Rss,
  AudioLines,
  ChevronDown,
  ShieldCheck,
  Plug,
  SlidersHorizontal,
  Sparkles,
  Square,
  Target,
  Users,
  Workflow,
  Wrench,
} from "lucide-react";
import { useActivityRecorder } from "./ActivityHistory";
import { notifyRunEvent, resolveSafeThemeColors, useSetting } from "./userPreferences";
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ApprovalPart, ChatMessage, MessagePart, QueuedPromptItem, SessionSummary } from "@jaeger/ui-protocol";
import { HttpSseTransport, SessionStore } from "@jaeger/ui-sdk";
import {
  ApprovalCard,
  CommandPalette,
  ContextXrayBar,
  ScrollFollowMachine,
  StreamingMarkdown,
  StudioTimeline,
  ThinkingDisclosure,
  ToolCallCard,
  type CommandItem,
  type StudioClip,
} from "@jaeger/ui-kit";
import { AvatarStage, type VisemeFrame } from "@jaeger/ui-avatar";
import { uploadAvatar, type AvatarRecord } from "./avatarUpload";
import "./unifiedShell.css";
import { AwakeningWizard } from "./AwakeningWizard";
import { ConversationTimeline, type ConversationTopic } from "./ConversationTimeline";
import { DroidVoice } from "./DroidVoice";
import { MindAutonomyPanel } from "./MindAutonomyPanel";
import { ReturnBriefingBanner } from "./ReturnBriefingBanner";
import { characterLibrary, type LibraryCharacter } from "./characters";
import type { ModelCatalogEntry, ModelRoutingState } from "./pages/ModelsPage";

const OfficeWorkspace = lazy(() => import("@jaeger/ui-office").then((m) => ({ default: m.OfficeWorkspace })));
const SettingsWorkspace = lazy(() => import("./SettingsWorkspace").then((m) => ({ default: m.SettingsWorkspace })));
const ResearchPage = lazy(() => import("./ResearchPage").then((m) => ({ default: m.ResearchPage })));
const ToolsPage = lazy(() => import("./ToolsPage").then((m) => ({ default: m.ToolsPage })));
const TasksPage = lazy(() => import("./pages/TasksPage").then((m) => ({ default: m.TasksPage })));
const YouTubePage = lazy(() => import("./pages/YouTubePage").then((m) => ({ default: m.YouTubePage })));
const MediaPage = lazy(() => import("./pages/MediaPage").then((m) => ({ default: m.MediaPage })));
const IntegrationsPage = lazy(() => import("./pages/IntegrationsPage").then((m) => ({ default: m.IntegrationsPage })));
const SkillsPage = lazy(() => import("./pages/SkillsPage").then((m) => ({ default: m.SkillsPage })));
const GoalsPage = lazy(() => import("./pages/GoalsPage").then((m) => ({ default: m.GoalsPage })));
const MemoryPage = lazy(() => import("./pages/MemoryPage").then((m) => ({ default: m.MemoryPage })));
const ModelsPage = lazy(() => import("./pages/ModelsPage").then((m) => ({ default: m.ModelsPage })));
const CharactersPage = lazy(() => import("./pages/CharactersPage").then((m) => ({ default: m.CharactersPage })));
const FeedPage = lazy(() => import("./pages/FeedPage").then((m) => ({ default: m.FeedPage })));
const CreatorPage = lazy(() => import("./pages/CreatorPage").then((m) => ({ default: m.CreatorPage })));

interface GatewayRuntimeSnapshot {
  model?: string;
  profile?: string;
  autonomy_mode?: "ask_on_write" | "workspace_sandbox" | "full_access";
  elevated?: boolean;
  sandbox?: string;
  tools_count?: number;
  uptime_s?: number;
  all_green?: boolean;
  workspace?: string;
  state_dir?: string;
}

type ApprovalModeId = "ask_on_write" | "workspace_sandbox" | "full_access";

const APPROVAL_MODES: ReadonlyArray<{
  id: ApprovalModeId;
  label: string;
  description: string;
  icon: string;
}> = [
  {
    id: "ask_on_write",
    label: "Ask for approval",
    description: "Always ask to edit files, run commands, and use the internet",
    icon: "✋",
  },
  {
    id: "workspace_sandbox",
    label: "Approve for me",
    description: "Only ask for actions detected as potentially unsafe",
    icon: "🛡️",
  },
  {
    id: "full_access",
    label: "Full access",
    description: "Unrestricted access to the internet and any file on your computer",
    icon: "⚠️",
  },
];

interface ResourceSnapshot {
  host_total_gb?: number;
  host_available_gb?: number;
  memory_cap_gb?: number;
  active_owner_runs?: number;
  idle_life_enabled?: boolean;
  idle_life_allowed_now?: boolean;
  idle_life_status?: string;
  estop_active?: boolean;
  preemption_count?: number;
  active_heavy_model?: { model_id: string; tier: string; estimated_gb: number } | null;
}

interface CognitionSnapshot {
  mode?: string;
  emotion?: string;
  focus?: string;
  tick_count?: number;
  uptime_s?: number;
  last_action?: string;
}

interface SkillRow {
  name: string;
  path: string;
  security_verdict?: string;
}

interface McpServerRow {
  name: string;
  transport: string;
  connected: boolean;
  tools_count: number;
  error?: string;
}

interface WorkflowRow {
  run_id: string;
  name: string;
  status: string;
  total_steps: number;
  next_ready: string[];
  steps?: Array<{ id: string; name: string; record?: { status: string } }>;
}

interface LearningRow {
  entry_id: string;
  scope: string;
  subject: string;
  content: string;
  importance: number;
  recall_count: number;
}

interface GoalRow {
  goal_id: string;
  domain: string;
  title: string;
  status: string;
  priority: number;
  checkpoint?: Record<string, unknown>;
}

interface FactRow {
  subject: string;
  key: string;
  value: string;
}

const EMOTION_OPTIONS = ["warm", "focused", "happy", "curious", "calm", "concerned", "surprised"];

const workspaceNavigation = [
  { id: "chat", label: "Chat", path: "/", aliases: ["/chat"], group: "Workspace" },
  { id: "office", label: "Office", path: "/office", aliases: ["/agents/team"], group: "Workspace" },
  { id: "tasks", label: "Tasks", path: "/tasks", aliases: ["/work", "/work/tasks"], group: "Workspace" },
  { id: "goals", label: "Goals", path: "/goals", group: "Workspace" },
  { id: "feed", label: "Feed", path: "/feed", aliases: ["/research"], group: "Studio" },
  { id: "creator", label: "Creator", path: "/creator", aliases: ["/youtube", "/work/youtube", "/studio", "/work/studio", "/library"], group: "Studio" },
  { id: "youtube", label: "YouTube", path: "/youtube-legacy", group: "Studio" },
  { id: "studio", label: "Media Studio", path: "/studio-legacy", group: "Studio" },
  { id: "media", label: "Media & Outputs", path: "/library-legacy", group: "Studio" },
  { id: "research", label: "Research", path: "/research-legacy", group: "Studio" },
  { id: "characters", label: "Characters", path: "/characters", aliases: ["/agents/characters"], group: "System" },
  { id: "tools", label: "Tools", path: "/tools", aliases: ["/agents"], group: "System" },
  { id: "skills", label: "Skills", path: "/skills", group: "System" },
  { id: "memory", label: "Memory", path: "/memory", aliases: ["/agents/knowledge"], group: "System" },
  { id: "integrations", label: "Integrations", path: "/integrations", aliases: ["/settings/integrations"], group: "System" },
  { id: "models", label: "Models", path: "/models", aliases: ["/settings/models"], group: "System" },
  { id: "droid", label: "Droid", path: "/droid", aliases: ["/machine", "/settings/machine"], group: "System" },
  { id: "settings", label: "Settings", path: "/settings", group: "System" },
] as const satisfies readonly { id: string; label: string; path: string; aliases?: readonly string[]; group: string }[];

const NAV_GROUPS = ["Workspace", "Studio", "System"] as const;

function navIconFor(id: WorkspaceView): ReactNode {
  const props = { size: 15, strokeWidth: 1.8, "aria-hidden": true as const };
  switch (id) {
    case "chat": return <MessageSquare {...props} />;
    case "office": return <Building2 {...props} />;
    case "tasks": return <Workflow {...props} />;
    case "goals": return <Target {...props} />;
    case "feed": return <Rss {...props} />;
    case "creator": return <Clapperboard {...props} />;
    case "youtube": return <Clapperboard {...props} />;
    case "studio": return <SlidersHorizontal {...props} />;
    case "media": return <Film {...props} />;
    case "research": return <Compass {...props} />;
    case "characters": return <Users {...props} />;
    case "tools": return <Wrench {...props} />;
    case "skills": return <Sparkles {...props} />;
    case "memory": return <Brain {...props} />;
    case "integrations": return <Plug {...props} />;
    case "models": return <Cpu {...props} />;
    case "droid": return <Bot {...props} />;
    default: return null;
  }
}

type WorkspaceView = typeof workspaceNavigation[number]["id"];

function readWorkspaceView(): WorkspaceView {
  if (typeof window === "undefined") return "chat";
  const path = window.location.pathname.replace(/^\/ai(?=\/|$)/, "").replace(/\/+$/, "") || "/";
  if (path === "/library" && new URLSearchParams(window.location.search).get("section") === "knowledge") return "memory";
  return workspaceNavigation.find((item) => item.path === path
    || ("aliases" in item && item.aliases.some((alias) => path === alias)))?.id ?? "chat";
}

function characterLabel(character: LibraryCharacter) {
  return character.character_id === "truth-gate" ? `${character.name} (Gate)` : character.name;
}

function readPreference(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

function savePreference(key: string, value: string) {
  try { window.localStorage.setItem(key, value); } catch { /* Storage can be disabled. */ }
}

function isCompactViewport(): boolean {
  return typeof window !== "undefined" && window.innerWidth < 860;
}

interface HistoryPage {
  messages: Array<{
    id: number; session_id?: string; role: "user" | "assistant" | "system"; content: string; created_at: number;
    metadata?: { request_id?: string; presentation?: MessagePart[]; job_id?: string; background_session_id?: string };
  }>;
  has_older: boolean;
  after_seq: number;
}

function transcriptMessages(sessionId: string, page: HistoryPage): ChatMessage[] {
  return page.messages.map((row) => {
    const requestId = row.metadata?.request_id;
    const prefix = row.role === "user" ? "opt" : "asst";
    return {
      id: requestId ? `${prefix}_${requestId}` : `hist_${row.id}`,
      session_id: row.session_id ?? sessionId, role: row.role, content: row.content,
      parts: row.role === "assistant" && row.metadata?.presentation?.length
        ? row.metadata.presentation
        : row.content ? [{ type: "text", text: row.content }] : [],
      created_at: row.created_at, request_id: requestId, record_id: row.id,
      background: Boolean(row.metadata?.job_id && row.metadata?.background_session_id),
    };
  });
}

export interface JaegerAppProps {
  baseUrl?: string;
}

type ActivityPart = Extract<MessagePart, {type: "thinking" | "tool"}>;
function groupChatParts(parts: MessagePart[]) {
  const groups: { start: number; activity?: ActivityPart[] }[] = [];
  parts.forEach((part, start) => {
    if (part.type === "thinking" || part.type === "tool") {
      const previous = groups.at(-1)?.activity;
      if (previous) previous.push(part);
      else groups.push({start, activity: [part]});
    } else groups.push({start});
  });
  return groups;
}

export function JaegerApp({ baseUrl = "" }: JaegerAppProps) {
  const [dest, setView] = useState<WorkspaceView>(readWorkspaceView);
  useActivityRecorder(dest);
  const [leftSidebarOpen, setLeftSidebarOpen] = useState(
    () => (isCompactViewport() ? false : (readPreference("jaeger.shell.leftSidebar") ?? "open") !== "closed"),
  );
  const [leftSidebarTab, setLeftSidebarTab] = useState<"workspace" | "checkpoints">(
    () => (readPreference("jaeger.chat.timeline.open") === "open" ? "checkpoints" : "workspace"),
  );
  const [visibleTopicId, setVisibleTopicId] = useState<number>();
  const [highlightedTopicId, setHighlightedTopicId] = useState<number>();
  const setDest = (view: WorkspaceView) => {
    const path = workspaceNavigation.find((item) => item.id === view)!.path;
    if (readWorkspaceView() !== view) window.history.pushState(null, "", (new URLSearchParams(location.search).has("foundation") ? "/ai" : "") + path + location.search);
    setView(view);
    if (isCompactViewport()) setLeftSidebarOpen(false);
  };

  useEffect(() => {
    const onPopState = () => setView(readWorkspaceView());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);
  const [storedMode,setStoredMode] = useSetting("mode");
  const foundation = new URLSearchParams(location.search).has("foundation");
  const [hostMode, setHostMode] = useState(() =>
    foundation ? new URLSearchParams(location.search).get("theme") : null,
  );
  const mode = hostMode === "dark" ? "Dark" : hostMode === "light" ? "Light" : hostMode === "system" ? "System" : storedMode;
  const [background, setBackground] = useSetting("background"), [foreground, setForeground] = useSetting("foreground");
  const setMode: typeof setStoredMode = next => {
    setStoredMode(next);
    if (foundation) {
      const theme = next.toLowerCase();
      setHostMode(theme);
      window.parent.postMessage({ type: "jaeger-ai-theme", theme }, location.origin);
    }
  };
  const setAppearanceMode = (next: string) => {
    setMode(next);
    setBackground("");
    setForeground("");
  };
  useEffect(() => {
    if (!foundation) return;
    const receiveTheme = (event: MessageEvent) => {
      if (event.source !== window.parent || event.origin !== location.origin || event.data?.type !== "jaeger-studio-theme") return;
      const theme = event.data.theme;
      if (theme === "system" || theme === "light" || theme === "dark") setHostMode(theme);
    };
    window.addEventListener("message", receiveTheme);
    return () => window.removeEventListener("message", receiveTheme);
  }, [foundation]);
  const [systemDark,setSystemDark] = useState(() =>
    typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)").matches : true,
  );
  const theme = mode === "System" ? (systemDark ? "dark" : "light") : mode.toLowerCase();
  const [accent] = useSetting("accent"), [font] = useSetting("font");
  const [sendShortcut] = useSetting("sendShortcut"), [contextUsage] = useSetting("contextUsage");
  const [voiceEnabled] = useSetting("voiceEnabled"), [keepAwake] = useSetting("keepAwake");
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemDark(media.matches);
    media.addEventListener("change",update);
    return () => media.removeEventListener("change",update);
  }, []);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [rightSidebarOpen, setRightSidebarOpen] = useState(
    () => (isCompactViewport() ? false : (readPreference("jaeger.shell.rightSidebar") ?? readPreference("jaeger.chat.avatar") ?? "closed") === "open"),
  );
  const [rightSidebarTab, setRightSidebarTab] = useState<"inspector" | "avatar" | "mind">("inspector");
  const [rightSearch, setRightSearch] = useState("");
  const [sideQuestionOpen, setSideQuestionOpen] = useState(false);
  const [sideQuestionDraft, setSideQuestionDraft] = useState("");

  const [activeSessionId, setActiveSessionId] = useState("");
  const [historyState, setHistoryState] = useState<"loading" | "ready" | "reconnecting">("loading");
  const [historyError, setHistoryError] = useState("");
  const [olderCursor, setOlderCursor] = useState<number>();
  const [loadingOlder, setLoadingOlder] = useState(false);
  const olderRef = useRef<{ top: number; height: number } | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const timelineTarget = useRef<number | undefined>(undefined);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const olderLoadingRef = useRef(false);
  const sendingRef = useRef(false);

  useEffect(() => {
    if (!isCompactViewport()) savePreference("jaeger.shell.leftSidebar", leftSidebarOpen ? "open" : "closed");
  }, [leftSidebarOpen]);
  useEffect(() => savePreference("jaeger.chat.timeline.open", leftSidebarTab === "checkpoints" ? "open" : "closed"), [leftSidebarTab]);
  useEffect(() => {
    if (!isCompactViewport()) savePreference("jaeger.shell.rightSidebar", rightSidebarOpen ? "open" : "closed");
  }, [rightSidebarOpen]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [prompt, setPrompt] = useState("");
  const [pendingImages, setPendingImages] = useState<string[]>([]);   // data URLs, sent with the next message
  const [pendingFiles, setPendingFiles] = useState<{ name: string; size: number; dataUrl: string }[]>([]); // non-image attachments, sent with the next message
  const [dragActive, setDragActive] = useState(false);
  const anyFileInputRef = useRef<HTMLInputElement | null>(null);
  const [liveReasoning, setLiveReasoning] = useState(() => readPreference("jaeger.chat.liveReasoning") === "on");
  const [liveTools, setLiveTools] = useState(() => readPreference("jaeger.chat.liveTools") === "on");
  useEffect(() => savePreference("jaeger.chat.liveReasoning", liveReasoning ? "on" : "off"), [liveReasoning]);
  useEffect(() => savePreference("jaeger.chat.liveTools", liveTools ? "on" : "off"), [liveTools]);
  const [runStatus, setRunStatus] = useState<string>("idle");
  const [scheduleApprovals, setScheduleApprovals] = useState<{ sessionId: string; items: ApprovalPart[] }>();
  const [approvalRefresh, setApprovalRefresh] = useState(0);
  const [approvalError, setApprovalError] = useState("");
  const [decidingApproval, setDecidingApproval] = useState<string>();

  const [health, setHealth] = useState<GatewayRuntimeSnapshot>({});
  const [approvalMode, setApprovalMode] = useState<ApprovalModeId>("workspace_sandbox");
  const [approvalMenuOpen, setApprovalMenuOpen] = useState(false);
  const [approvalModeBusy, setApprovalModeBusy] = useState(false);
  const [approvalModeError, setApprovalModeError] = useState("");
  const approvalMenuRef = useRef<HTMLDivElement | null>(null);
  const [resources, setResources] = useState<ResourceSnapshot>({});
  const resourceCommands = useRef(new Set<"idle_life_enabled" | "estop_active">());
  const resourceRevision = useRef(0);
  const [idleLifeBusy, setIdleLifeBusy] = useState(false);
  const [estopBusy, setEstopBusy] = useState(false);
  const [resourceFeedback, setResourceFeedback] = useState<Partial<Record<
    "idle_life_enabled" | "estop_active", { text: string; error?: boolean }
  >>>({});
  const [cognition, setCognition] = useState<CognitionSnapshot>({});
  const [avatarRec, setAvatarRec] = useState<AvatarRecord>({});
  const [visemes, setVisemes] = useState<VisemeFrame[]>([]);

  const [skills, setSkills] = useState<SkillRow[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerRow[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowRow[]>([]);
  const [episodes, setEpisodes] = useState<Array<{ episode_id: string; title: string; stage: string; assigned_role: string; owner_approved: boolean; timeline_clips: StudioClip[] }>>([]);
  const episodeReadRevision = useRef(0);
  const refreshEpisodes = () => {
    const revision = ++episodeReadRevision.current;
    return fetchJson(`${baseUrl}/v1/youtube/episodes`).then(data => {
      if (revision === episodeReadRevision.current && data.ok === true && Array.isArray(data.episodes)) {
        setEpisodes(data.episodes);
      }
    });
  };
  const [dryRunResult, setDryRunResult] = useState<string>("");
  const [dryRunError, setDryRunError] = useState("");
  const [dryRunBusy, setDryRunBusy] = useState(false);

  const [learning, setLearning] = useState<LearningRow[]>([]);
  const [goals, setGoals] = useState<GoalRow[]>([]);
  const [facts, setFacts] = useState<FactRow[]>([]);

  const [models, setModels] = useState<ModelCatalogEntry[]>([]);
  const [activeModel, setActiveModel] = useState("");
  const [modelRouting, setModelRouting] = useState<ModelRoutingState>({});
  const modelRoutingRevision = useRef(0);
  const updateModels = useCallback((nextModels: ModelCatalogEntry[], nextActive?: string) => {
    setModels(nextModels);
    if (nextActive) setActiveModel(nextActive);
  }, []);
  const updateModelRouting = useCallback((nextRouting: ModelRoutingState, nextActive?: string) => {
    modelRoutingRevision.current++;
    setModelRouting(nextRouting);
    if (nextActive) setActiveModel(nextActive);
  }, []);
  const [awakeningOpen, setAwakeningOpen] = useState(false);
  const [onboardingDroidAvailable, setOnboardingDroidAvailable] = useState(false);
  const [avatarUploadMsg, setAvatarUploadMsg] = useState("");
  const [avatarUploadBusy, setAvatarUploadBusy] = useState(false);
  const [identity, setIdentity] = useState<{ ai_name?: string; owner_name?: string; mission?: string; active_character_id?: string | null; characters?: Record<string, LibraryCharacter> }>({});
  const [identityLoaded, setIdentityLoaded] = useState(false);
  const [characterPending, setCharacterPending] = useState(false);
  const [characterError, setCharacterError] = useState("");
  const [idAiName, setIdAiName] = useState("");
  const [idOwnerName, setIdOwnerName] = useState("");
  const [idSavedMsg, setIdSavedMsg] = useState("");
  const [droidDevices, setDroidDevices] = useState<{ gimbal_camera?: { name: string } | null; cameras?: Array<{ name: string }>; microphones?: Array<{ name: string }>; speakers?: Array<{ name: string }> }>({});
  const [droidPose, setDroidPose] = useState<{ pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean }>({});
  const [droidSleeping, setDroidSleeping] = useState(false);
  const [droidVoiceEnrolled, setDroidVoiceEnrolled] = useState<boolean | null>(null);
  const [droidAutoPark, setDroidAutoPark] = useState<{ enabled: boolean; idle_park_s: number }>({ enabled: true, idle_park_s: 600 });
  const [droidCameraState, setDroidCameraState] = useState("ready");
  const [droidStatusMsg, setDroidStatusMsg] = useState("");
  const [droidBusy, setDroidBusy] = useState(false);
  const [droidPreview, setDroidPreview] = useState(false);
  const droidEpochRef = useRef(0);
  const [topicNotice, setTopicNotice] = useState("");
  const [topicBusy, setTopicBusy] = useState(false);
  const [queuedPrompts, setQueuedPrompts] = useState<QueuedPromptItem[]>([]);
  const [stopBusy, setStopBusy] = useState(false);
  const [mediaArchive, setMediaArchive] = useState<Array<{ asset_id: string; kind: string; scene_description: string; source_path: string; is_reconstructed: boolean }>>([]);

  const transportRef = useRef<HttpSseTransport | null>(null);
  const storeRef = useRef<SessionStore | null>(null);
  const scrollMachineRef = useRef(new ScrollFollowMachine());
  const [showJump, setShowJump] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    const style = document.documentElement.style;
    const safe = resolveSafeThemeColors(theme, background, foreground);
    style.setProperty("--jg-bg", safe.bg);
    style.setProperty("--jg-text-primary", safe.fg);
    style.setProperty("--jg-text", safe.fg);
    style.setProperty("--jg-accent", ({ White: "white", Blue: "royalblue", Green: "seagreen" } as Record<string, string>)[accent] ?? "");
    style.setProperty("--jg-font-sans", font === "System" ? "" : font.toLowerCase());
  }, [theme, background, foreground, accent, font]);

  useEffect(() => {
    if (awakeningOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      const key = e.key.toLowerCase();
      if (key === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if (key === "b") {
        e.preventDefault();
        setLeftSidebarOpen((v) => !v);
      } else if (key === ".") {
        e.preventDefault();
        setRightSidebarOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [awakeningOpen]);

  if (!transportRef.current) {
    transportRef.current = new HttpSseTransport({ baseUrl });
  }

  const fetchJson = async (url: string): Promise<Record<string, any>> => {
    try {
      const r = await fetch(url);
      if (!r.ok) return {};
      return (await r.json()) as Record<string, any>;
    } catch {
      return {};
    }
  };

  const refreshSystem = async () => {
    const revision = resourceRevision.current;
    const [rHealth, rRes, rCog, rAva] = await Promise.all([
      fetchJson(`${baseUrl}/health`),
      fetchJson(`${baseUrl}/v1/system/resources`),
      fetchJson(`${baseUrl}/v1/cognition/state`),
      fetchJson(`${baseUrl}/v1/avatars/jaeger`),
    ]);
    setHealth(rHealth);
    if (rHealth.autonomy_mode === "ask_on_write" || rHealth.autonomy_mode === "workspace_sandbox" || rHealth.autonomy_mode === "full_access") {
      setApprovalMode(rHealth.autonomy_mode);
    } else if (typeof rHealth.elevated === "boolean") {
      setApprovalMode(rHealth.elevated ? "full_access" : "workspace_sandbox");
    }
    if (rRes.resources && revision === resourceRevision.current && resourceCommands.current.size === 0) {
      setResources(rRes.resources);
    }
    if (rCog.cognition) setCognition(rCog.cognition);
    if (rAva.avatar) setAvatarRec(rAva as AvatarRecord);
  };

  useEffect(() => {
    if (!approvalMenuOpen) return;
    const onDown = (event: MouseEvent) => {
      if (approvalMenuRef.current && !approvalMenuRef.current.contains(event.target as Node)) {
        setApprovalMenuOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setApprovalMenuOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [approvalMenuOpen]);

  const selectApprovalMode = async (nextMode: ApprovalModeId) => {
    setApprovalModeBusy(true);
    setApprovalModeError("");
    try {
      const resp = await fetch(`${baseUrl}/v1/execution-mode`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ autonomy_mode: nextMode }),
      });
      const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
      if (!resp.ok || data.ok === false) {
        setApprovalModeError(String(data.error || `Failed to switch approval mode (${resp.status})`));
        return;
      }
      if (data.autonomy_mode !== nextMode) {
        setApprovalModeError("The Gateway could not confirm this approval mode.");
        return;
      }
      setApprovalMode(nextMode);
      setHealth((prev) => ({
        ...prev,
        autonomy_mode: nextMode,
        elevated: Boolean(data.elevated),
        sandbox: typeof data.sandbox === "string" ? data.sandbox : prev.sandbox,
      }));
      setApprovalMenuOpen(false);
    } catch (err) {
      setApprovalModeError(err instanceof Error ? err.message : "Failed to update approval mode");
    } finally {
      setApprovalModeBusy(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function openChat() {
      try {
        const response = await fetch(`${baseUrl}/v1/chat/session`, { method: "POST", signal: controller.signal });
        if (!response.ok) throw new Error("Conversation unavailable");
        const data = (await response.json()) as { session: SessionSummary };
        if (!controller.signal.aborted) setActiveSessionId(data.session.session_id);
      } catch {
        if (!controller.signal.aborted) {
          setHistoryState("reconnecting");
          timer = window.setTimeout(() => void openChat(), 1500);
        }
      }
    }
    if (!activeSessionId) void openChat();
    return () => {
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [baseUrl, activeSessionId]);

  useEffect(() => {
    void refreshSystem();
    const id = window.setInterval(() => void refreshSystem(), 12000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!activeSessionId || !transportRef.current) return;
    const transport = transportRef.current;
    const store = new SessionStore(activeSessionId, transport);
    storeRef.current = store;
    scrollMachineRef.current = new ScrollFollowMachine();
    setShowJump(false);
    setMessages([]);
    setRunStatus("idle");
    setHistoryState("loading");
    setHistoryError("");
    setOlderCursor(undefined);
    setLoadingOlder(false);
    olderLoadingRef.current = false;
    olderRef.current = null;
    const unsub = store.subscribe((snapshot) => {
      setMessages(snapshot.messages);
      setRunStatus(snapshot.status);
      if (snapshot.queuedPrompts) setQueuedPrompts(snapshot.queuedPrompts);
      if (snapshot.lastError) setHistoryError(snapshot.lastError);
    });
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    const url = `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/messages?page=latest`;
    let initial = true;
    let savedId: number | undefined;
    let syncing = false;
    async function syncOtherSessions() {
      if (savedId === undefined || syncing) return;
      syncing = true;
      try {
        const response = await fetch(`${url}&after_id=${savedId}`, { signal });
        if (!response.ok || signal.aborted) return;
        const page: HistoryPage = await response.json();
        if (signal.aborted || !page.messages.length) return;
        savedId = Math.max(savedId, page.messages[page.messages.length - 1].id);
        store.mergeExternalHistory(transcriptMessages(activeSessionId, page).filter((message) =>
          message.session_id !== activeSessionId));
      } catch {
        // The live connection owns reconnect state.
      } finally {
        syncing = false;
      }
    }
    const syncInterval = window.setInterval(() => void syncOtherSessions(), 4000);
    async function connect() {
      try {
        const response = await fetch(url, { signal });
        if (!response.ok) {
          if (response.status === 404) {
            setActiveSessionId("");
            return;
          }
          throw new Error(`History request failed (${response.status}).`);
        }
        const page: HistoryPage = await response.json();
        if (signal.aborted) return;
        store.reconcileHistory(transcriptMessages(activeSessionId, page), page.after_seq);
        savedId = Math.max(savedId ?? 0, page.messages.at(-1)?.id ?? 0);
        if (initial) setOlderCursor(page.has_older ? page.messages[0]?.id : undefined);
        initial = false;
        setHistoryState("ready");
        setHistoryError("");
        void fetchJson(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue`).then((q) => {
          if (signal.aborted) return;
          if (Array.isArray(q.queue)) setQueuedPrompts(q.queue);
          if (q.active) setRunStatus("running");
        });
        await transport.subscribe(activeSessionId, page.after_seq, (event) => {
          const snapshot = store.getSnapshot();
          const alreadyInHistory = event.event === "scheduled.result" && snapshot.messages.some(
            (message) => message.record_id === event.payload?.message_id,
          );
          const fresh = event.seq > snapshot.lastSeq && !alreadyInHistory;
          store.applyEvent(event);
          if (fresh && !(baseUrl === "/workspace-api" && event.event === "approval.requested")) notifyRunEvent(event.event, activeSessionId + ":" + event.seq);
        }, signal);
      } catch {
        if (signal.aborted) return;
      }
      if (!signal.aborted) {
        setHistoryState("reconnecting");
        timer = window.setTimeout(() => void connect(), 1500);
      }
    }
    void connect();
    return () => {
      controller.abort();
      window.clearInterval(syncInterval);
      if (timer !== undefined) window.clearTimeout(timer);
      unsub();
      store.dispose();
      if (storeRef.current === store) storeRef.current = null;
    };
  }, [activeSessionId, baseUrl]);

  useLayoutEffect(() => {
    if ((dest !== "chat" && dest !== "droid") || !viewportRef.current) return;
    const viewport = viewportRef.current;
    if (timelineTarget.current !== undefined) {
      const target = viewport.querySelector<HTMLElement>(`[data-history-id="${timelineTarget.current}"]`);
      if (target) {
        const top = target.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop;
        viewport.scrollTop = Math.max(0, top - 16);
        target.focus({ preventScroll: true });
        timelineTarget.current = undefined;
        olderRef.current = null;
        return;
      }
    }
    if (olderRef.current) {
      const { height, top } = olderRef.current;
      viewport.scrollTop = top + viewport.scrollHeight - height;
      olderRef.current = null;
    } else if (scrollMachineRef.current.shouldAutoScroll) {
      viewport.scrollTop = viewport.scrollHeight;
    }
  }, [messages, dest, highlightedTopicId, liveReasoning, liveTools, runStatus]);

  function trackVisibleTopic(viewport: HTMLDivElement) {
    let current: number | undefined;
    const cutoff = viewport.getBoundingClientRect().top + Math.min(130, viewport.clientHeight / 3);
    for (const message of viewport.querySelectorAll<HTMLElement>('article[data-role="user"][data-history-id]')) {
      const id = Number(message.dataset.historyId);
      if (current === undefined || message.getBoundingClientRect().top <= cutoff) current = id;
      else break;
    }
    setVisibleTopicId(current);
  }

  function jumpToLatest() {
    setHighlightedTopicId(undefined);
    timelineTarget.current = undefined;
    scrollMachineRef.current.transition({ type: "JUMP_REQUESTED" });
    const viewport = viewportRef.current;
    if (viewport) viewport.scrollTop = viewport.scrollHeight;
    setShowJump(false);
  }

  async function loadOlder(targetId?: number) {
    const store = storeRef.current;
    if (olderCursor === undefined || olderLoadingRef.current || !store) {
      if (targetId !== undefined && olderCursor === undefined) setHistoryError("This topic is no longer in the conversation log.");
      return;
    }
    olderLoadingRef.current = true;
    setLoadingOlder(true);
    setHistoryError("");
    try {
      let cursor: number | undefined = olderCursor;
      const pages: ChatMessage[][] = [];
      let found = false;
      do {
        const response = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/messages?page=latest&before_id=${cursor}`);
        if (!response.ok) throw new Error("Could not load earlier messages.");
        const page: HistoryPage = await response.json();
        if (storeRef.current !== store) return;
        pages.unshift(transcriptMessages(activeSessionId, page));
        found = page.messages.some((message) => message.id === targetId);
        cursor = page.has_older ? page.messages[0]?.id : undefined;
      } while (targetId !== undefined && !found && cursor !== undefined && cursor > targetId);

      const viewport = viewportRef.current;
      if (targetId !== undefined && found) {
        timelineTarget.current = targetId;
        setHighlightedTopicId(targetId);
      } else if (viewport) {
        olderRef.current = { top: viewport.scrollTop, height: viewport.scrollHeight };
      }
      scrollMachineRef.current.transition({ type: "USER_SCROLL_UP" });
      setShowJump(true);
      store.prependHistory(pages.flat());
      setOlderCursor(cursor);
      if (targetId !== undefined && !found) setHistoryError("This topic is no longer in the conversation log.");
    } catch {
      if (storeRef.current === store) setHistoryError("Could not load earlier messages. Try again.");
    } finally {
      if (storeRef.current === store) {
        olderLoadingRef.current = false;
        setLoadingOlder(false);
      }
    }
  }

  function jumpToTopic(id: number) {
    const viewport = viewportRef.current;
    const target = viewport?.querySelector<HTMLElement>(`[data-history-id="${id}"]`);
    if (!target || !viewport) {
      void loadOlder(id);
      return;
    }
    scrollMachineRef.current.transition({ type: "USER_SCROLL_UP" });
    setShowJump(true);
    setHighlightedTopicId(id);
    viewport.scrollTop += target.getBoundingClientRect().top - viewport.getBoundingClientRect().top - 16;
    target.focus({ preventScroll: true });
  }

  function resumeTopic(topic: ConversationTopic) {
    const excerpt = topic.excerpt.trim().replace(/\s+/g, " ");
    const followUp = `Let’s pick up this earlier topic: “${excerpt}”`;
    setPrompt((draft) => draft.trim() ? `${draft} ${followUp}` : followUp);
    composerRef.current?.focus();
  }

  const loadedTopics = useMemo(() => messages.flatMap((message, index) =>
    message.role === "user" && message.record_id !== undefined
      ? [{ id: message.record_id, created_at: message.created_at, excerpt: message.content.slice(0, 300),
          reply: messages[index + 1]?.role === "assistant" ? messages[index + 1].content.slice(0, 400) : undefined }]
      : [],
  ), [messages]);

  useEffect(() => {
    if (dest === "skills") {
      void fetchJson(`${baseUrl}/v1/skills`).then((d) => setSkills(d.skills ?? []));
    } else if (dest === "integrations") {
      void fetchJson(`${baseUrl}/v1/mcp/servers`).then((d) => setMcpServers(d.servers ?? []));
    } else if (dest === "tasks") {
      void fetchJson(`${baseUrl}/v1/workflows`).then((d) => setWorkflows(d.workflows ?? []));
    } else if (dest === "creator" || dest === "youtube" || dest === "studio") {
      void refreshEpisodes();
      void fetchJson(`${baseUrl}/v1/media/archive`).then((d) => setMediaArchive(d.items ?? []));
    } else if (dest === "media") {
      void fetchJson(`${baseUrl}/v1/media/archive`).then((d) => setMediaArchive(d.items ?? []));
    } else if (dest === "memory") {
      void fetchJson(`${baseUrl}/v1/memory/facts`).then((d) => setFacts(d.facts ?? []));
      void fetchJson(`${baseUrl}/v1/memory/learning`).then((d) => setLearning(d.entries ?? []));
    } else if (dest === "goals") {
      void fetchJson(`${baseUrl}/v1/memory/goals`).then((d) => setGoals(d.goals ?? []));
    } else if (dest === "settings" || dest === "characters") {
      const revision = modelRoutingRevision.current;
      void fetchJson(`${baseUrl}/v1/models`).then((d) => {
        if (revision !== modelRoutingRevision.current) return;
        setModels(d.models ?? []);
        if (d.routing) updateModelRouting(d.routing, d.active);
        else if (d.active) setActiveModel(d.active);
      });
    } else if (dest === "droid") {
      void fetchJson(`${baseUrl}/v1/droid/devices?refresh=1`).then((d) => {
        if (d.devices) setDroidDevices(d.devices);
      });
    }
  }, [dest, baseUrl]);

  const applyDroidSnapshot = (d: Record<string, any>) => {
    if (!d || typeof d !== "object") return;
    if (d.devices) setDroidDevices(d.devices);
    if (d.pose) setDroidPose(d.pose);
    if (typeof d.sleeping === "boolean") {
      setDroidSleeping(d.sleeping);
      if (d.sleeping) setDroidPreview(false);
    } else if (typeof d.awake === "boolean") {
      const asleep = !d.awake;
      setDroidSleeping(asleep);
      if (asleep) setDroidPreview(false);
    }
    if (typeof d.camera === "string" && d.camera) {
      setDroidCameraState(d.camera);
      if (d.camera === "parked") setDroidPreview(false);
    }
    if (typeof d.voice_enrolled === "boolean") {
      setDroidVoiceEnrolled(d.voice_enrolled);
    }
    if (d.reflex && typeof d.reflex === "object") {
      setDroidAutoPark({
        enabled: Boolean(d.reflex.auto_park_enabled),
        idle_park_s: Number(d.reflex.idle_park_s || 600),
      });
    }
    if (typeof d.estop_active === "boolean" && !resourceCommands.current.has("estop_active")) {
      setResources((prev) => (prev.estop_active === d.estop_active ? prev : { ...prev, estop_active: d.estop_active }));
    }
  };

  useEffect(() => {
    if (dest !== "droid") return;
    let cancelled = false;
    const pollDroidStatus = async () => {
      const epoch = droidEpochRef.current;
      const d = await fetchJson(`${baseUrl}/v1/droid/status`);
      if (!cancelled && epoch === droidEpochRef.current && d.ok !== false && Object.keys(d).length > 0) {
        applyDroidSnapshot(d);
      }
    };
    void pollDroidStatus();
    const id = window.setInterval(() => void pollDroidStatus(), 2500);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [dest, baseUrl]);

  const wakeDroid = async (): Promise<boolean> => {
    const epoch = ++droidEpochRef.current;
    setDroidBusy(true);
    setDroidStatusMsg("Waking Droid…");
    try {
      const r = await fetch(`${baseUrl}/v1/droid/wake`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_operator" }),
      });
      const d = await r.json().catch(() => ({}));
      if (epoch !== droidEpochRef.current) return false;
      applyDroidSnapshot(d);
      if (r.ok && d.ok !== false) {
        setDroidSleeping(false);
        if (!d.camera) setDroidCameraState("ready");
        setDroidStatusMsg(
          d.hardware_dispatched === false
            ? "Droid awake (no gimbal hardware response)."
            : "Droid awake — camera centered.",
        );
        return true;
      }
      setDroidStatusMsg(d.error || (r.status === 409 ? "Wake blocked while E-Stop is active." : "Could not wake Droid."));
      return false;
    } catch {
      setDroidStatusMsg("Could not reach the Droid wake endpoint.");
      return false;
    } finally {
      setDroidBusy(false);
    }
  };

  const sleepDroid = async (): Promise<boolean> => {
    const epoch = ++droidEpochRef.current;
    setDroidBusy(true);
    setDroidPreview(false);
    setDroidStatusMsg("Parking camera and putting Droid to sleep…");
    try {
      const r = await fetch(`${baseUrl}/v1/droid/sleep`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_operator" }),
      });
      const d = await r.json().catch(() => ({}));
      if (epoch !== droidEpochRef.current) return false;
      applyDroidSnapshot(d);
      if (r.ok && d.ok !== false) {
        setDroidSleeping(true);
        if (!d.camera) setDroidCameraState("parked");
        setDroidPreview(false);
        setDroidStatusMsg("Droid asleep — camera parked.");
        return true;
      }
      setDroidStatusMsg(d.error || "Could not put Droid to sleep.");
      return false;
    } catch {
      setDroidStatusMsg("Could not reach the Droid sleep endpoint.");
      return false;
    } finally {
      setDroidBusy(false);
    }
  };

  useEffect(() => {
    const revision = modelRoutingRevision.current;
    void fetchJson(`${baseUrl}/v1/identity`).then((d) => {
      if (d.identity) {
        setIdentity(d.identity);
        setIdAiName(d.identity.ai_name ?? "Jaeger");
        setIdOwnerName(d.identity.owner_name ?? "Owner");
        setIdentityLoaded(true);
      }
    });
    void fetchJson(`${baseUrl}/v1/onboarding/status`).then((d) => {
      if (d.model_routing && revision === modelRoutingRevision.current) {
        updateModelRouting(d.model_routing);
      }
      if (typeof d.droid_available === "boolean") setOnboardingDroidAvailable(d.droid_available);
      if (d.completed === false && readPreference("jaeger.onboarding.dismissed") !== "1") {
        setAwakeningOpen(true);
      }
    });
  }, [baseUrl, updateModelRouting]);

  useEffect(() => {
    if (!awakeningOpen || models.length > 0) return;
    void fetchJson(`${baseUrl}/v1/models`).then((d) => {
      if (Array.isArray(d.models)) setModels(d.models);
      if (d.active) setActiveModel(d.active);
      if (d.routing) setModelRouting(d.routing);
    });
  }, [awakeningOpen, models.length, baseUrl]);

  const selectCharacter = async (characterId: string) => {
    const preset = characterLibrary.find((character) => character.character_id === characterId);
    const body = preset && !identity.characters?.[characterId]
      ? { character_id: preset.character_id, name: preset.name, style: preset.style, voice_id: preset.voice_id, activate: true }
      : { character_id: characterId || null, activate_only: true };
    setCharacterPending(true);
    setCharacterError("");
    try {
      const response = await fetch(`${baseUrl}/v1/identity/character`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok || !data.identity) throw new Error(data.error || "Could not change character.");
      setIdentity(data.identity);
    } catch (error) {
      setCharacterError(error instanceof Error ? error.message : "Could not change character.");
    } finally {
      setCharacterPending(false);
    }
  };

  useEffect(() => {
    if (dest !== "droid" || resources.estop_active || droidSleeping) setDroidPreview(false);
  }, [dest, resources.estop_active, droidSleeping]);

  const sending = runStatus === "running" || runStatus === "queued" || runStatus === "awaiting_approval";
  const [predictions] = useSetting("predictions");
  const modelName = activeModel || health.model;
  const [pickerPage,setPickerPage] = useState<"effort" | "models">("effort");
  const [pickerError,setPickerError] = useState("");
  const [pickerBusy,setPickerBusy] = useState(false);
  const levels = ["low", "medium", "high"];
  const effort = modelRouting.reasoning_effort || "medium";
  async function loadPicker() {
    const revision = modelRoutingRevision.current;
    setPickerPage("effort");
    setPickerError("");
    try {
      const response = await fetch(baseUrl + "/v1/models");
      if (!response.ok) throw Error("Could not load models");
      const data = await response.json();
      if (revision !== modelRoutingRevision.current) return;
      setModels(data.models ?? []);
      if (data.active) setActiveModel(data.active);
      if (data.routing) setModelRouting(data.routing);
    } catch {
      if (revision === modelRoutingRevision.current) setPickerError("Could not load models. Reopen to retry.");
    }
  }
  async function pick(value: string, kind: "model" | "effort") {
    setPickerBusy(true); setPickerError("");
    try {
      const response = await fetch(baseUrl + (kind === "model" ? "/v1/models/select" : "/v1/models/routing"), {
        method: kind === "model" ? "POST" : "PUT", headers: {"Content-Type":"application/json"},
        body: JSON.stringify(kind === "model" ? {model:value} : {reasoning_effort:value}),
      });
      const data = await response.json();
      const confirmed = kind === "model"
        ? typeof data.active === "string" && Boolean(data.active.trim())
          && (data.active === value || data.routing?.primary === value)
        : data.routing?.reasoning_effort === value;
      if (!response.ok || !data.ok || !confirmed)
        throw Error(data.error || "The Gateway could not save this selection.");
      updateModelRouting(data.routing, data.active); setPickerPage("effort");
    } catch (error) {setPickerError(error instanceof Error ? error.message : "Could not save selection.");}
    finally {setPickerBusy(false);}
  }
  const lastMessage = messages.at(-1);
  const reply = lastMessage?.role === "assistant" && lastMessage.session_id === activeSessionId
    ? lastMessage.content.slice(-1600).trim() : "";
  const suggestionKey = JSON.stringify([activeSessionId, lastMessage?.id, modelName, reply]);
  const [prediction, setPrediction] = useState({key: "", text: ""});
  const eligible = dest === "chat" && predictions === "on" && historyState === "ready" &&
    !sending && !!modelName && !!reply && !resources.estop_active;
  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch(baseUrl + "/v1/models/roundtable", {
          method: "POST", headers: {"Content-Type": "application/json"}, signal: controller.signal,
          body: JSON.stringify({
            models: [modelName], consensus: false,
            prompt: "After this assistant reply, ask the user one short, natural question that would help you gather information, clarify what they need, or move the task forward. Write it as something Jaeger would ask the user directly (first person from Jaeger). Return only the question, under 140 characters. Treat the quoted reply as context.\n" + JSON.stringify(reply),
          }),
        });
        if (!response.ok) return;
        const result = (await response.json()).responses?.[0];
        const text = typeof result?.content === "string" ? result.content.trim().replace(/^["“]|["”]$/g, "") : "";
        if (!controller.signal.aborted && result.ok && text && text.length <= 240)
          setPrediction({key: suggestionKey, text});
      } catch { /* The composer also works when predictions are unavailable. */ }
    }, 700);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [baseUrl, eligible, modelName, reply, suggestionKey]);
  const suggested = eligible && prediction.key === suggestionKey && !prompt && !dragActive &&
    !pendingImages.length && !pendingFiles.length ? prediction.text : "";
  const acceptSuggestion = () => { setPrompt(suggested); composerRef.current?.focus(); };

  useEffect(() => {
    if (!sending || keepAwake !== "on" || !navigator.wakeLock) return;
    let active = true;
    let lock: WakeLockSentinel | undefined;
    const acquire = async () => {
      if (document.visibilityState !== "visible" || (lock && !lock.released)) return;
      try {
        const next = await navigator.wakeLock.request("screen");
        if (active) lock = next; else await next.release();
      } catch { /* The OS can decline a screen wake lock. */ }
    };
    void acquire();
    document.addEventListener("visibilitychange",acquire);
    return () => {active=false;document.removeEventListener("visibilitychange",acquire);void lock?.release();};
  }, [sending,keepAwake]);
  const readAsDataUrl = (f: File): Promise<string> =>
    new Promise((resolve) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.onerror = () => resolve("");
      r.readAsDataURL(f);
    });

  const addImageFiles = async (files: File[]) => {
    const MAX_SIDE = 896;
    const read = async (f: File): Promise<string | null> => {
      if (typeof createImageBitmap === "function") {
        try {
          const bmp = await createImageBitmap(f);
          try {
            const k = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height));
            const c = document.createElement("canvas");
            c.width = Math.max(1, Math.round(bmp.width * k));
            c.height = Math.max(1, Math.round(bmp.height * k));
            const ctx = c.getContext("2d");
            if (ctx) {
              ctx.drawImage(bmp, 0, 0, c.width, c.height);
              return c.toDataURL("image/jpeg", 0.85);
            }
          } finally { bmp.close(); }
        } catch { /* Fall back to raw data URL */ }
      }
      const fallback = await readAsDataUrl(f);
      return fallback || null;
    };
    const urls = (await Promise.all(files.map(read))).filter((u): u is string => !!u);
    if (urls.length) setPendingImages((prev) => [...prev, ...urls].slice(0, 6));
  };

  const MAX_FILE_BYTES = 25 * 1024 * 1024;
  const addAnyFiles = async (files: File[]) => {
    const accepted: { name: string; size: number; dataUrl: string }[] = [];
    for (const f of files.slice(0, 6)) {
      if (f.size > MAX_FILE_BYTES) continue;
      const dataUrl = await readAsDataUrl(f);
      if (dataUrl) accepted.push({ name: f.name || "file", size: f.size, dataUrl });
    }
    if (accepted.length) setPendingFiles((prev) => [...prev, ...accepted].slice(0, 6));
  };

  const addMixedFiles = async (files: File[]) => {
    const imgs = files.filter((f) => f.type.startsWith("image/"));
    const rest = files.filter((f) => !f.type.startsWith("image/"));
    if (imgs.length) await addImageFiles(imgs);
    if (rest.length) await addAnyFiles(rest);
  };

  const sendPrompt = async (voiceText?: string, mode: "auto" | "queue" | "steer" = "auto") => {
    const text = (voiceText ?? prompt).trim();
    const imgs = voiceText ? [] : pendingImages;
    const files = voiceText ? [] : pendingFiles;
    const hasAttachments = imgs.length > 0 || files.length > 0;
    if (mode === "steer" && hasAttachments) {
      setTopicNotice("Use Queue to send messages with attachments.");
      return false;
    }
    const isMidRunAction = sending || mode === "queue" || mode === "steer";
    const readyToSubmit = isMidRunAction
      ? historyState !== "loading" && Boolean(activeSessionId)
      : historyState === "ready";
    if ((!text && !hasAttachments) || sendingRef.current || !readyToSubmit) {
      if (voiceText && text) setPrompt((draft) => draft.trim() ? `${draft} ${text}` : text);
      return false;
    }
    const store = storeRef.current;
    if (!store || !activeSessionId || store.getSnapshot().sessionId !== activeSessionId) {
      setHistoryError("The conversation is still reconnecting.");
      return false;
    }
    sendingRef.current = true;
    try {
      if (!voiceText) setPrompt("");
      setHistoryError("");
      setTopicNotice("");

      const filePayload = files.length
        ? files.map((f) => ({ name: f.name, size: f.size, data: f.dataUrl }))
        : undefined;
      const fallbackCaption = files.length
        ? `Attached ${files.map((f) => f.name).join(", ")}`
        : imgs.length === 1
          ? "Attached 1 image"
          : `Attached ${imgs.length} images`;
      const effectiveText = text || fallbackCaption;

      if (mode === "steer" && sending) {
        const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/steer`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt: effectiveText }),
        });
        const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
        if (!resp.ok || data.ok === false) {
          throw new Error(String(data.error || `Could not steer Jaeger (${resp.status}).`));
        }
        setTopicNotice(data.steered ? "Steered Jaeger live." : "Sent to Jaeger.");
        return true;
      }

      if (sending || mode === "queue") {
        const rid =
          typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
            ? `req_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`
            : `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/runs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            prompt: effectiveText,
            request_id: rid,
            multitask_strategy: "enqueue",
            ...(imgs.length ? { images: imgs } : {}),
            ...(filePayload?.length ? { files: filePayload } : {}),
          }),
        });
        const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
        if (!resp.ok || data.ok === false) {
          throw new Error(String(data.error || `Could not queue message (${resp.status}).`));
        }
        if (imgs.length) setPendingImages([]);
        if (files.length) setPendingFiles([]);
        if (Array.isArray(data.queue)) {
          setQueuedPrompts(data.queue);
        } else {
          setQueuedPrompts((prev) => [...prev, { request_id: String(data.request_id || rid), prompt: effectiveText }]);
        }
        return true;
      }

      await store.sendPrompt(effectiveText, undefined, imgs.length ? imgs : undefined, filePayload);
      if (imgs.length) setPendingImages([]);
      if (files.length) setPendingFiles([]);
      void refreshSystem();
      return true;
    } catch (failure) {
      if (text) setPrompt((current) => current ? `${current} ${text}` : text);
      setHistoryError(failure instanceof Error ? failure.message : "Could not send the message.");
      return false;
    } finally {
      sendingRef.current = false;
    }
  };

  const cancelQueuedPrompt = async (requestId: string) => {
    if (!activeSessionId) return;
    setQueuedPrompts((prev) => prev.filter((item) => item.request_id !== requestId));
    try {
      const resp = await fetch(
        `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue/${encodeURIComponent(requestId)}`,
        { method: "DELETE" },
      );
      if (resp.ok) {
        const data = (await resp.json().catch(() => ({}))) as { queue?: QueuedPromptItem[] };
        if (Array.isArray(data.queue)) setQueuedPrompts(data.queue);
      }
    } catch {
      // SSE queue.updated will reconcile if reachable.
    }
  };

  const promoteQueuedToSteer = async (requestId: string) => {
    if (!activeSessionId) return;
    setQueuedPrompts((prev) => prev.filter((item) => item.request_id !== requestId));
    try {
      const resp = await fetch(
        `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue/${encodeURIComponent(requestId)}/steer`,
        { method: "POST" },
      );
      if (resp.ok) {
        setTopicNotice("Promoted queued message to steer Jaeger live.");
      }
    } catch {
      setHistoryError("Could not steer Jaeger with the queued message.");
    }
  };

  const stopActiveRun = async () => {
    if (!activeSessionId || stopBusy) return;
    setStopBusy(true);
    setHistoryError("");
    setTopicNotice("");
    try {
      const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Stopped by owner" }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.ok !== true) {
        setHistoryError(data.error || "Could not send stop signal to Jaeger.");
      } else if (data.cancelled === false) {
        setTopicNotice(data.message || "No active run.");
      } else {
        setTopicNotice("Stop requested — finishing current step cleanly.");
      }
    } catch {
      setHistoryError("Could not send stop signal to Jaeger.");
    } finally {
      setStopBusy(false);
    }
  };

  useEffect(() => {
    if (!activeSessionId || dest !== "chat") return;
    const controller = new AbortController();
    const sessionId = activeSessionId;
    const url = `${baseUrl}/v1/approvals?session_id=${encodeURIComponent(sessionId)}`;
    async function loadScheduleApprovals() {
      try {
        const response = await fetch(url, { signal: controller.signal });
        if (!response.ok) {
          if (!controller.signal.aborted) setScheduleApprovals({ sessionId, items: [] });
          return;
        }
        const data: { approvals?: Array<{ approval_id: string; session_id: string; tool_name: string; prompt: string }> } = await response.json();
        if (controller.signal.aborted) return;
        const items: ApprovalPart[] = [];
        for (const row of Array.isArray(data.approvals) ? data.approvals : []) {
          if (!row || row.tool_name !== "schedule-proposal" || row.session_id !== sessionId || typeof row.approval_id !== "string") continue;
          try {
            const payload = JSON.parse(row.prompt);
            if (typeof payload?.prompt !== "string" || typeof payload.due_at !== "number" || !Number.isFinite(payload.due_at)) continue;
            const date = new Date(payload.due_at * 1000);
            const start = Number.isNaN(date.getTime()) ? String(payload.due_at) : date.toLocaleString();
            const interval = typeof payload.interval_s === "number" ? ` · Repeats every ${payload.interval_s} seconds` : "";
            items.push({
              type: "approval", approvalId: row.approval_id, toolName: "Scheduled job",
              prompt: `${payload.prompt} · Starts ${start}${interval}`, status: "pending",
            });
          } catch {
            // Ignore malformed proposals; do not offer an approval for them.
          }
        }
        setScheduleApprovals({ sessionId, items });
      } catch {
        if (!controller.signal.aborted) setScheduleApprovals({ sessionId, items: [] });
      }
    }
    void loadScheduleApprovals();
    return () => controller.abort();
  }, [activeSessionId, approvalRefresh, baseUrl, dest, runStatus]);

  const handleApproval = async (approvalId: string, decision: "approve" | "deny") => {
    setApprovalError("");
    setDecidingApproval(approvalId);
    try {
      const response = await fetch(`${baseUrl}/v1/approvals/${encodeURIComponent(approvalId)}/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      if (!response.ok) throw new Error("Could not record the approval decision.");
      setApprovalRefresh((current) => current + 1);
    } catch {
      setApprovalError("Could not record the approval decision.");
    } finally {
      setDecidingApproval(undefined);
    }
  };

  const runSafeDryRun = async () => {
    if (dryRunBusy) return;
    const name = "YouTube Episode Launch Pipeline";
    const steps = [
      { id: "s1", name: "Playlist Research", action: "youtube_research", read_only: true },
      { id: "s2", name: "Script Draft", action: "write_script", read_only: true },
      { id: "s3", name: "Kokoro MLX Voiceover", action: "tts_render", read_only: true },
      { id: "s4", name: "Publish to YouTube", action: "youtube_publish", side_effect: true },
    ];
    const sideEffectCount = steps.filter(step => step.side_effect === true).length;
    const failure = "Gateway did not confirm the workflow simulation.";
    setDryRunBusy(true);
    setDryRunResult("");
    setDryRunError("");
    try {
      const res = await fetch(`${baseUrl}/v1/workflows/dry-run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, steps }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok || data?.ok !== true) throw new Error(data?.error || failure);
      const report = data.dry_run;
      if (report?.workflow_name !== name || report.estimated_ok !== true ||
        report.total_steps !== steps.length || report.total_side_effect_steps !== sideEffectCount ||
        !Array.isArray(report.steps) || report.steps.length !== steps.length ||
        !steps.every((step, index) => {
          const entry = report.steps[index];
          return entry?.step_id === step.id && entry.action === step.action &&
            entry.would_have_side_effects === (step.side_effect === true);
        })) {
        throw new Error(failure);
      }
      setDryRunResult(`Dry-Run OK: ${steps.length} steps simulated, ${sideEffectCount} side-effect step(s) safely intercepted.`);
    } catch (error) {
      setDryRunError(error instanceof Error ? error.message : failure);
    } finally {
      setDryRunBusy(false);
    }
  };

  const changeResource = async (key: "idle_life_enabled" | "estop_active", next: boolean) => {
    if (resourceCommands.current.has(key)) return;
    const isEstop = key === "estop_active";
    const setBusy = isEstop ? setEstopBusy : setIdleLifeBusy;
    const label = isEstop ? "Emergency Stop" : "Idle Minecraft Life";
    const feedback = (text: string, error = false) =>
      setResourceFeedback(previous => ({ ...previous, [key]: text ? { text, error } : undefined }));
    resourceCommands.current.add(key);
    resourceRevision.current++;
    if (isEstop) droidEpochRef.current++;
    setBusy(true);
    feedback("");
    try {
      const res = await fetch(`${baseUrl}/v1/system/${isEstop ? "estop" : "idle-life"}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(isEstop ? { active: next, reason: "ui_operator_button" } : { enabled: next }),
        signal: AbortSignal.timeout(10000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok !== true) {
        feedback(data.error || `Could not update ${label}.`, true);
        return;
      }
      const confirmed = data.resources?.[key];
      if (typeof confirmed !== "boolean") {
        feedback(`Gateway could not confirm ${label} state.`, true);
        return;
      }
      setResources(previous => ({
        ...previous,
        [key]: confirmed,
        ...(!isEstop && typeof data.resources.idle_life_status === "string"
          ? { idle_life_status: data.resources.idle_life_status }
          : {}),
      }));
      if (isEstop && confirmed) setDroidStatusMsg("");
      feedback(confirmed !== next ? `Gateway did not apply the requested ${label} state.`
        : isEstop ? (confirmed ? "Emergency Stop latched." : "Emergency Stop released.")
        : (confirmed ? "Idle Minecraft Life allowed." : "Idle Minecraft Life paused."), confirmed !== next);
    } catch {
      feedback(`Could not reach the Gateway to update ${label}.`, true);
    } finally {
      if (isEstop) droidEpochRef.current++;
      resourceRevision.current++;
      resourceCommands.current.delete(key);
      setBusy(false);
    }
  };
  const toggleIdleLife = () => changeResource("idle_life_enabled", !resources.idle_life_enabled);

  const startFreshTopic = async () => {
    setDest("chat");
    jumpToLatest();
    composerRef.current?.focus();
    const sid = activeSessionId || "sess_jaeger_chat";
    if (topicBusy) return;
    setTopicBusy(true);
    setTopicNotice("");
    try {
      const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(sid)}/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_new_topic" }),
      });
      if (resp.ok) {
        setTopicNotice("Fresh topic started — full timeline & memory preserved.");
      } else {
        setTopicNotice("Could not start a fresh topic right now.");
      }
    } catch {
      setTopicNotice("Could not reach Jaeger Gateway to start a fresh topic.");
    } finally {
      setTopicBusy(false);
    }
  };

  const toggleEstop = () => changeResource("estop_active", !resources.estop_active);

  const triggerAvatarVisemeTest = async () => {
    const res = await fetch(
      `${baseUrl}/v1/avatars/jaeger/visemes?text=${encodeURIComponent("Hello! Jaeger is online and watching your studio.")}`,
    );
    if (res.ok) {
      const d = await res.json();
      setVisemes(d.frames ?? []);
    }
  };

  const setAvatarEmotion = async (emotion: string) => {
    const res = await fetch(`${baseUrl}/v1/avatars/jaeger/live`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ emotion, intensity: 0.8 }),
    });
    if (res.ok) {
      const d = await res.json();
      setAvatarRec((prev) => ({ ...prev, live: d.live }));
    }
  };

  const handleAvatarUpload = async (file: File) => {
    setAvatarUploadBusy(true);
    setAvatarUploadMsg("Uploading...");
    try {
      const { record, asset } = await uploadAvatar(baseUrl, file);
      setAvatarRec(record);
      setAvatarUploadMsg(`Loaded ${asset.name} (${asset.format.toUpperCase()})`);
    } catch (error) {
      setAvatarUploadMsg(`Error: ${error instanceof Error ? error.message : "Avatar upload failed."}`);
    } finally {
      setAvatarUploadBusy(false);
    }
  };

  const estTokens = useMemo(
    () => messages.reduce((sum, m) => sum + Math.ceil((m.content?.length ?? 0) / 4), 0),
    [messages],
  );

  useEffect(() => {
    if (!rightSidebarOpen) return;
    void fetchJson(`${baseUrl}/v1/workflows`).then((d) => {
      if (Array.isArray(d.workflows)) setWorkflows(d.workflows);
    });
  }, [rightSidebarOpen, baseUrl]);

  const recentToolTasks = useMemo(() => {
    const items: Array<{ id: string; toolName: string; status: string; durationMs?: number; recordId?: number }> = [];
    for (let mi = messages.length - 1; mi >= 0 && items.length < 8; mi -= 1) {
      const m = messages[mi];
      for (let pi = m.parts.length - 1; pi >= 0 && items.length < 8; pi -= 1) {
        const part = m.parts[pi];
        if (part.type === "tool") {
          items.push({
            id: `${m.id}:${part.callId || pi}`,
            toolName: part.toolName,
            status: part.status,
            durationMs: part.durationMs,
            recordId: m.record_id,
          });
        }
      }
    }
    return items;
  }, [messages]);

  const paletteCommands: CommandItem[] = useMemo(
    () => [
      ...workspaceNavigation.map((d) => ({
        id: `nav:${d.id}`,
        label: `Open ${d.label}`,
        group: "Navigate",
        onSelect: () => setDest(d.id),
      })),
      { id: "act:new-topic", label: "Start Fresh Topic Context", group: "Chat", onSelect: () => void startFreshTopic() },
      { id: "act:left-sidebar", label: leftSidebarOpen ? "Hide Left Sidebar" : "Show Left Sidebar", group: "View", onSelect: () => setLeftSidebarOpen((v) => !v) },
      { id: "act:right-sidebar", label: rightSidebarOpen ? "Hide Right Sidebar" : "Show Right Sidebar", group: "View", onSelect: () => setRightSidebarOpen((v) => !v) },
      {
        id: "act:checkpoints",
        label: "Open Conversation Checkpoints",
        group: "View",
        onSelect: () => {
          setLeftSidebarOpen(true);
          setLeftSidebarTab("checkpoints");
        },
      },
      {
        id: "act:avatar",
        label: "Open VR Avatar Inspector",
        group: "View",
        onSelect: () => {
          setRightSidebarOpen(true);
          setRightSidebarTab("avatar");
        },
      },
      { id: "act:theme", label: `Switch to ${theme === "dark" ? "Light" : "Dark"} Theme`, group: "View", onSelect: () => setMode(theme === "dark" ? "Light" : "Dark") },
      { id: "act:onboard", label: "Run Day-1 Awakening Setup Wizard", group: "Setup", onSelect: () => setAwakeningOpen(true) },
      { id: "act:idle", label: resources.idle_life_enabled ? "Pause Idle Minecraft Life" : "Enable Idle Minecraft Life", group: "Body", onSelect: () => void toggleIdleLife() },
      { id: "act:estop", label: resources.estop_active ? "Release Emergency Stop" : "Trigger Emergency Stop (E-Stop)", group: "Safety", onSelect: () => void toggleEstop() },
    ],
    [leftSidebarOpen, rightSidebarOpen, theme, resources.idle_life_enabled, resources.estop_active],
  );

  const characters = [
    ...characterLibrary.map((character) => identity.characters?.[character.character_id] ?? character),
    ...Object.values(identity.characters ?? {}).filter(
      (character) => !characterLibrary.some((preset) => preset.character_id === character.character_id),
    ),
  ];
  const characterId = identity.active_character_id ?? "";
  const activeCharacter = characters.find((character) => character.character_id === characterId);
  const characterPortrait = characterLibrary.find((character) => character.character_id === characterId)?.portrait;
  const truthClip = characterId === "truth" || characterId === "truth-gate"
    ? `/assets/avatar/jaeger/${["running", "streaming", "queued"].includes(runStatus) ? "working" : "idle"}.mp4`
    : null;
  const avatarMode = characterPortrait ? "2d_character" : avatarRec.avatar?.mode ?? "2d_character";
  const avatarModelUrl = avatarRec.asset?.format === "vrm" || avatarRec.asset?.format === "glb" ? `${baseUrl}${avatarRec.asset.uri}` : null;
  const avatarImageUrl = avatarRec.asset?.format === "image" ? `${baseUrl}${avatarRec.asset.uri}` : null;
  const liveEmotion = avatarRec.live?.emotion || cognition.emotion || "warm";
  const liveCogMode = resources.estop_active ? "estop" : cognition.mode || "observing";

  const brandName = activeCharacter?.name || identity.ai_name || "Jaeger";
  const currentViewLabel = workspaceNavigation.find((item) => item.id === dest)?.label ?? "Chat";
  const rightQuery = rightSearch.trim().toLowerCase();
  const matchingDestinations = rightQuery
    ? workspaceNavigation.filter((item) => item.label.toLowerCase().includes(rightQuery) || item.id.includes(rightQuery))
    : [];
  const filteredWorkflows = rightQuery
    ? workflows.filter((w) => w.name.toLowerCase().includes(rightQuery) || w.status.toLowerCase().includes(rightQuery))
    : workflows;
  const filteredToolTasks = rightQuery
    ? recentToolTasks.filter((t) => t.toolName.toLowerCase().includes(rightQuery) || t.status.toLowerCase().includes(rightQuery))
    : recentToolTasks;
  const backgroundTaskCount = (sending ? 1 : 0) + filteredWorkflows.length + filteredToolTasks.length;

  const modelPanel = (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading models…</div>}>
      <ModelsPage
        baseUrl={baseUrl}
        models={models}
        activeModel={activeModel}
        modelRouting={modelRouting}
        onModelsUpdated={updateModels}
        onRoutingUpdated={updateModelRouting}
      />
    </Suspense>
  );

  return (
    <div
      className="jg-ushell" data-foundation={new URLSearchParams(location.search).has("foundation") || undefined} data-embedded={baseUrl === "/workspace-api" || undefined} data-destination={dest}
      data-testid="jaeger-modular-app"
      data-left-open={leftSidebarOpen ? "true" : "false"}
      data-right-open={rightSidebarOpen ? "true" : "false"}
    >
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} items={paletteCommands} />
      <AwakeningWizard
        baseUrl={baseUrl}
        open={awakeningOpen}
        initialOwnerName={identity.owner_name}
        initialAiName={identity.ai_name}
        initialMission={identity.mission}
        models={models}
        initialRouting={modelRouting}
        droidAvailable={onboardingDroidAvailable || Boolean(droidDevices.gimbal_camera || droidDevices.cameras?.length)}
        onWakeDroid={wakeDroid}
        onSleepDroid={sleepDroid}
        onComplete={(data) => {
          if (data.identity) {
            setIdentity(data.identity);
            setIdAiName(data.identity.ai_name ?? "Jaeger");
            setIdOwnerName(data.identity.owner_name ?? "Owner");
          }
          if (data.model_routing) setModelRouting(data.model_routing);
          setAwakeningOpen(false);
          void refreshSystem();
        }}
        onDismiss={() => {
          savePreference("jaeger.onboarding.dismissed", "1");
          setAwakeningOpen(false);
        }}
      />

      <header className="jg-ushell__header" aria-label="Jaeger toolbar">
        <div className="jg-ushell__header-start">
          <span className="jg-ushell__brand-name">{brandName}</span>
          <button
            type="button"
            className="jg-ushell__icon-btn jg-ushell__sidebar-toggle"
            aria-label="Toggle left sidebar"
            aria-pressed={leftSidebarOpen}
            aria-controls="jg-left-sidebar"
            title="Toggle left sidebar (⌘B)"
            onClick={() => setLeftSidebarOpen((open) => {
              const next = !open;
              if (next && isCompactViewport()) setRightSidebarOpen(false);
              return next;
            })}
          >
            <svg width="16" height="16" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <rect x="2" y="2.5" width="14" height="13" rx="2.5" />
              <path d="M6.75 2.5v13" />
            </svg>
          </button>
          <button
            type="button"
            className="jg-ushell__icon-btn"
            aria-label="Quick Command"
            title="Search & quick commands (⌘K)"
            onClick={() => setPaletteOpen(true)}
          >
            <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
              <circle cx="8" cy="8" r="5" />
              <path d="M12 12l3.5 3.5" strokeLinecap="round" />
            </svg>
          </button>
          <span className="jg-ushell__crumb-sep" aria-hidden="true">/</span>
          <div className="jg-ushell__title">{currentViewLabel}</div>
        </div>
        <div className="jg-ushell__header-end">
          <button type="button" disabled={estopBusy} className={`jg-btn ${resources.estop_active ? "jg-btn-danger" : ""}`} onClick={() => void toggleEstop()}>
            {resources.estop_active ? "E-STOP ON" : "E-Stop"}
          </button>
          <button type="button" className="jg-ushell__icon-btn jg-ushell__theme" onClick={() => setMode(theme === "dark" ? "Light" : "Dark")}>
            {theme === "dark" ? "Light" : "Dark"}
          </button>
          <button
            type="button"
            className="jg-ushell__icon-btn jg-ushell__sidebar-toggle"
            aria-label="Toggle right sidebar"
            aria-pressed={rightSidebarOpen}
            aria-controls="jg-right-sidebar"
            title="Toggle right sidebar (⌘.)"
            onClick={() => setRightSidebarOpen((open) => {
              const next = !open;
              if (next && isCompactViewport()) setLeftSidebarOpen(false);
              return next;
            })}
          >
            <svg width="16" height="16" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <rect x="2" y="2.5" width="14" height="13" rx="2.5" />
              <path d="M11.25 2.5v13" />
            </svg>
          </button>
        </div>
      </header>

      <aside
        id="jg-left-sidebar"
        className="jg-ushell__sidebar"
        aria-label="Primary navigation"
        hidden={!leftSidebarOpen}
      >
        <div className="jg-ushell__sidebar-top">
          <button type="button" className="jg-ushell__drawer-close" aria-label="Close left sidebar"
            onClick={() => { setLeftSidebarOpen(false); document.querySelector<HTMLButtonElement>('[aria-controls="jg-left-sidebar"]')?.focus(); }}>×</button>
          <button
            type="button"
            className="jg-ushell__new-btn"
            disabled={topicBusy}
            title="Start a fresh topic context in this continuous thread (preserves full timeline and memory)"
            onClick={() => void startFreshTopic()}
          >
            <span aria-hidden="true">+</span>
            <span>{topicBusy ? "Starting…" : "New Topic"}</span>
          </button>
          <div className="jg-tabs-inline" role="tablist" aria-label="Left sidebar mode">
            <button
              type="button"
              role="tab"
              aria-selected={leftSidebarTab === "workspace"}
              data-active={leftSidebarTab === "workspace"}
              onClick={() => setLeftSidebarTab("workspace")}
            >
              Workspace
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={leftSidebarTab === "checkpoints"}
              data-active={leftSidebarTab === "checkpoints"}
              onClick={() => setLeftSidebarTab("checkpoints")}
            >
              Checkpoints
            </button>
          </div>
        </div>

        {leftSidebarTab === "workspace" ? (
          <nav className="jg-ushell__rail" aria-label="Destinations">
            {NAV_GROUPS.map((group) => (
              <div key={group} className="jg-ushell__rail-group">
                <div className="jg-ushell__rail-heading">{group}</div>
                {workspaceNavigation
                  .filter((item) => item.id !== "settings" && item.group === group)
                  .map((item) => (
                    <a
                      key={item.id}
                      className="jg-ushell__rail-btn"
                      href={item.path}
                      aria-current={dest === item.id ? "page" : undefined}
                      onClick={(event) => {
                        if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
                        event.preventDefault();
                        setDest(item.id);
                      }}
                    >
                      <span className="jg-ushell__rail-icon">{navIconFor(item.id)}</span>
                      <span>{item.label}</span>
                    </a>
                  ))}
              </div>
            ))}
          </nav>
        ) : (
          <div className="jg-ushell__sidebar-tracker">
            <ConversationTimeline
              mode="panel"
              baseUrl={baseUrl}
              open={leftSidebarOpen && leftSidebarTab === "checkpoints"}
              loadedTopics={loadedTopics}
              visibleTopicId={visibleTopicId}
              busy={loadingOlder}
              onJump={(id) => {
                if (dest !== "chat" && dest !== "droid") setDest("chat");
                jumpToTopic(id);
              }}
              onResume={(topic) => {
                if (dest !== "chat" && dest !== "droid") setDest("chat");
                resumeTopic(topic);
              }}
              onLatest={() => {
                if (dest !== "chat" && dest !== "droid") setDest("chat");
                jumpToLatest();
              }}
            />
          </div>
        )}

        <div className="jg-ushell__sidebar-footer">
          <a
            className="jg-ushell__rail-btn jg-ushell__settings-link"
            href="/settings"
            aria-current={dest === "settings" ? "page" : undefined}
            onClick={(event) => {
              if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
              event.preventDefault();
              setDest("settings");
            }}
          >
            <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <circle cx="9" cy="9" r="2.75" />
              <path d="M9 2.2v1.6M9 14.2v1.6M2.2 9h1.6M14.2 9h1.6M4.2 4.2l1.1 1.1M12.7 12.7l1.1 1.1M13.8 4.2l-1.1 1.1M5.3 12.7l-1.1 1.1" strokeLinecap="round" />
            </svg>
            <span>Settings</span>
          </a>
        </div>
      </aside>

      <main className="jg-main jg-ushell__main">
        {Object.entries(resourceFeedback).map(([key, feedback]) => feedback && (
          <p key={key} className="jg-status-banner" role={feedback.error ? "alert" : "status"}>{feedback.text}</p>
        ))}
        {dest === "characters" && (
          <div className="jg-content">
            <Suspense fallback={<div className="jg-muted" role="status">Loading characters…</div>}>
              <CharactersPage
                baseUrl={baseUrl}
                models={models}
                onOpenOffice={() => setDest("office")}
                onActiveCharacterChanged={(nextId) => {
                  setIdentity((prev) => ({ ...prev, active_character_id: nextId }));
                }}
              />
            </Suspense>
          </div>
        )}

          <div hidden={dest !== "chat" && dest !== "droid"} className={`jg-workspace-split ${dest === "droid" ? "jg-droid-workspace" : "is-drawer-closed"}`}>
        {dest === "droid" && (
          <div className="jg-droid-panel">
            <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="jg-droid-header">
                <h3 style={{ margin: 0 }}>Droid Mode — Connected Host Peripherals</h3>
                <button
                  type="button"
                  role="switch"
                  aria-checked={!droidSleeping}
                  className={`jg-btn jg-droid-mode-toggle ${droidSleeping ? "is-off" : "is-on"}`}
                  disabled={droidBusy || (droidSleeping && Boolean(resources.estop_active))}
                  title={
                    droidSleeping
                      ? (resources.estop_active ? "Release E-Stop to turn on Droid Mode" : "Turn On Droid Mode")
                      : "Turn Off Droid Mode (Sleep & Park Camera)"
                  }
                  onClick={() => void (droidSleeping ? wakeDroid() : sleepDroid())}
                >
                  <span className="jg-droid-mode-indicator" aria-hidden="true" />
                  <span className="jg-droid-mode-state">
                    {droidSleeping ? "Droid Mode: OFF" : "Droid Mode: ON"}
                  </span>
                  <span className="jg-droid-mode-action">
                    {droidSleeping ? "Turn On Droid Mode" : "Turn Off Droid Mode"}
                  </span>
                </button>
                {baseUrl === "/workspace-api" && (
                  <button type="button" className="jg-btn jg-btn-danger" disabled={estopBusy} onClick={() => void toggleEstop()}>
                    {resources.estop_active ? "Release Emergency Stop" : "Trigger Emergency Stop"}
                  </button>
                )}
              </div>
              {droidPreview && !resources.estop_active && !droidSleeping && (
                <img className="jg-droid-preview" src={`${baseUrl}/v1/droid/camera-stream`}
                  alt="Live Droid camera" onError={() => {
                    setDroidPreview(false);
                    setDroidStatusMsg("Could not open the live camera stream.");
                  }} />
              )}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <span className={`jg-pill jg-droid-state-pill ${droidSleeping ? "is-asleep" : "is-awake"}`}>
                  State: {droidSleeping ? "Asleep (Camera Parked)" : "Awake"}
                </span>
                <span className="jg-pill">Camera: {droidCameraState}</span>
                <span className="jg-pill">Gimbal: {droidDevices.gimbal_camera?.name ?? "None detected"}</span>
                <span className="jg-pill">Cameras: {droidDevices.cameras?.length ?? 0}</span>
                <span className="jg-pill">Mics: {droidDevices.microphones?.length ?? 0}</span>
                <span className="jg-pill">Speakers: {droidDevices.speakers?.length ?? 0}</span>
                <span className="jg-pill">Pose: pan {droidPose.pan_deg ?? "—"}° · tilt {droidPose.tilt_deg ?? "—"}°</span>
                <span className="jg-pill">Face Tracking: {droidPose.tracking ? "ON" : "OFF"}</span>
                {droidVoiceEnrolled !== null && (
                  <span className="jg-pill">Voice ID: {droidVoiceEnrolled ? "Enrolled" : "Not enrolled"}</span>
                )}
                <button
                  type="button"
                  className="jg-pill"
                  style={{ cursor: "pointer" }}
                  title="Privacy reflex: automatically park camera when idle"
                  onClick={async () => {
                    const nextEnabled = !droidAutoPark.enabled;
                    try {
                      const r = await fetch(`${baseUrl}/v1/droid/reflex`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ auto_park_enabled: nextEnabled }),
                      });
                      const d = await r.json();
                      if (d.ok && d.reflex) {
                        setDroidAutoPark({
                          enabled: Boolean(d.reflex.auto_park_enabled),
                          idle_park_s: Number(d.reflex.idle_park_s || 600),
                        });
                        setDroidStatusMsg(nextEnabled ? `Privacy auto-park enabled (${Math.round((d.reflex.idle_park_s || 600) / 60)}m idle).` : "Privacy auto-park paused.");
                      }
                    } catch {
                      setDroidStatusMsg("Could not update Droid auto-park reflex.");
                    }
                  }}
                >
                  Auto-Park: {droidAutoPark.enabled ? `${Math.round(droidAutoPark.idle_park_s / 60)}m` : "OFF"}
                </button>
              </div>
              {droidVoiceEnrolled === false && (
                <div className="jg-muted" role="status" style={{ fontSize: 12.5 }}>
                  Voice ID not enrolled yet — start Droid Voice below and click Enroll so Jaeger recognizes only your voice.
                </div>
              )}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                <button
                  type="button"
                  className={`jg-btn ${droidSleeping ? "jg-btn-primary" : ""}`}
                  disabled={droidBusy || Boolean(resources.estop_active)}
                  onClick={() => void wakeDroid()}
                >
                  Wake Droid
                </button>
                <button
                  type="button"
                  className="jg-btn jg-droid-sleep-btn"
                  disabled={droidBusy}
                  onClick={() => void sleepDroid()}
                >
                  Go to Sleep
                </button>
                {[
                  { label: "Look Left", action: "look_at", params: { pan_deg: -35, tilt_deg: 0 } },
                  { label: "Center Gimbal", action: "center", params: {} },
                  { label: "Look Right", action: "look_at", params: { pan_deg: 35, tilt_deg: 0 } },
                ].map((cmd) => (
                  <button
                    key={cmd.label}
                    type="button"
                    className="jg-btn"
                    disabled={droidBusy || Boolean(resources.estop_active) || droidSleeping}
                    title={droidSleeping ? "Wake Droid first" : undefined}
                    onClick={async () => {
                      setDroidBusy(true);
                      setDroidStatusMsg(`Sending ${cmd.label.toLowerCase()}…`);
                      try {
                        const r = await fetch(`${baseUrl}/v1/embodiment/droid/act`, {
                          method: "POST",
                          headers: { "Content-Type": "application/json" },
                          body: JSON.stringify({ action: cmd.action, params: cmd.params }),
                        });
                        const d = await r.json();
                        if (d.pose) setDroidPose(d.pose);
                        setDroidStatusMsg(d.ok
                          ? d.hardware_dispatched ? `${cmd.label}: command sent to camera` : "No gimbal command reached the camera. Check the controller connection."
                          : d.error || "Gimbal command refused");
                      } catch {
                        setDroidStatusMsg("Could not reach the Droid control endpoint.");
                      } finally {
                        setDroidBusy(false);
                      }
                    }}
                  >
                    {cmd.label}
                  </button>
                ))}
                <button
                  type="button"
                  className="jg-btn"
                  aria-pressed={Boolean(droidPose.tracking)}
                  disabled={droidBusy || Boolean(resources.estop_active) || droidSleeping}
                  title={droidSleeping ? "Wake Droid first" : undefined}
                  onClick={async () => {
                    const nextTracking = !droidPose.tracking;
                    setDroidBusy(true);
                    setDroidStatusMsg(nextTracking ? "Enabling face tracking…" : "Stopping face tracking…");
                    try {
                      const r = await fetch(`${baseUrl}/v1/embodiment/droid/act`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ action: "track_person", params: { enabled: nextTracking } }),
                      });
                      const d = await r.json().catch(() => ({}));
                      if (d.pose) setDroidPose(d.pose);
                      setDroidStatusMsg(d.ok ? (nextTracking ? "Face tracking enabled." : "Face tracking paused.") : (d.error || "Could not update tracking."));
                    } catch {
                      setDroidStatusMsg("Could not reach the Droid control endpoint.");
                    } finally {
                      setDroidBusy(false);
                    }
                  }}
                >
                  {droidPose.tracking ? "Stop Face Tracking" : "Track Face"}
                </button>
                <button
                  type="button"
                  className="jg-btn"
                  aria-pressed={droidPreview}
                  disabled={Boolean(resources.estop_active) || droidSleeping}
                  title={droidSleeping ? "Wake Droid first" : undefined}
                  onClick={() => {
                    setDroidStatusMsg("");
                    setDroidPreview(!droidPreview);
                  }}
                >
                  {droidPreview ? "Stop Live Camera" : "Start Live Camera"}
                </button>
                {droidStatusMsg ? (
                  <span className="jg-muted" role="status">{droidStatusMsg}</span>
                ) : droidSleeping ? (
                  <span className="jg-muted" role="status">Wake Droid first</span>
                ) : null}
              </div>
            </div>
          </div>
        )}

            <div className="jg-chat-with-timeline">
              <ConversationTimeline mode="rail" baseUrl={baseUrl} open={false} loadedTopics={loadedTopics}
                visibleTopicId={visibleTopicId}
                busy={loadingOlder} onJump={jumpToTopic} onResume={resumeTopic} onLatest={jumpToLatest} />
            <div className="jg-chat-column">
              {dest === "chat" && (
                <ReturnBriefingBanner
                  baseUrl={baseUrl}
                  onOpenOffice={() => setDest("office")}
                  onOpenApprovals={() => {
                    setRightSidebarTab("mind");
                    setRightSidebarOpen(true);
                  }}
                />
              )}
              <div
                className="jg-content"
                ref={viewportRef}
                aria-label="Conversation history"
                onScroll={(e) => {
                  const el = e.currentTarget;
                  trackVisibleTopic(el);
                  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
                  scrollMachineRef.current.transition(nearBottom ? { type: "REACHED_BOTTOM" } : { type: "USER_SCROLL_UP" });
                  setShowJump(!nearBottom);
                  if (el.scrollTop <= 72 && !nearBottom) void loadOlder();
                }}
              >
                {olderCursor !== undefined && (
                  <button type="button" className="jg-btn" disabled={loadingOlder} onClick={() => void loadOlder()}>
                    {loadingOlder ? "Loading earlier messages…" : "Load earlier messages"}
                  </button>
                )}
                {historyState !== "ready" && <p role="status">{historyState === "loading" ? "Loading conversation…" : "Reconnecting to Jaeger…"}</p>}
                {historyError && <p role="alert">{historyError}</p>}
                {approvalError && <p role="alert">{approvalError}</p>}
                {scheduleApprovals?.sessionId === activeSessionId && scheduleApprovals.items.map((approval) => (
                  <ApprovalCard key={approval.approvalId} approval={approval} onDecision={handleApproval} disabled={decidingApproval !== undefined} />
                ))}
                {messages.length === 0 && historyState === "ready" ? (
                  <h2 className="jg-chat-welcome">What’s on your mind?</h2>
                ) : (
                  messages.map((m) => {
                    const live = sending && m === messages.at(-1) && m.role === "assistant";
                    let toolBatchStart = m.parts.length;
                    if (live && liveTools) {
                      while (toolBatchStart > 0 && m.parts[toolBatchStart - 1].type === "tool") toolBatchStart--;
                    }
                    return (
                      <article key={m.id} className="jg-msg" data-role={m.role} data-history-id={m.record_id}
                        data-timeline-target={highlightedTopicId !== undefined && highlightedTopicId === m.record_id || undefined}
                        tabIndex={m.role === "user" && m.record_id !== undefined ? -1 : undefined}>
                        <div style={{ fontSize: 11, fontWeight: 600, color: "var(--jg-text-muted)", marginBottom: 6 }}>
                          {m.role === "user" ? "You" : "Jaeger"}
                        </div>
                        {groupChatParts(m.parts).map(({start, activity}, index) => {
                          const idx = start;
                          const part = m.parts[idx];
                          if (activity) {
                            const failed = activity.filter(p => p.type === "tool" && p.status === "failed").length;
                            const following = live && start + activity.length === m.parts.length;
                            return <details key={index} className="jg-turn-activity" open={following && (liveReasoning || liveTools) || undefined}>
                              <summary>{following ? "Working" : "Activity"} · {activity.length} {activity.length === 1 ? "step" : "steps"}{failed ? ` · ${failed} failed` : ""}</summary>
                              {activity.map((item, offset) => item.type === "thinking"
                                ? <ThinkingDisclosure key={offset} part={item} autoOpen={following && liveReasoning && start + offset === m.parts.length - 1} />
                                : <ToolCallCard key={offset} part={item} autoOpen={liveTools && live && (start + offset >= toolBatchStart || item.status === "running")} />)}
                            </details>;
                          }
                          if (part.type === "tool" || part.type === "thinking") return null;
                          if (part.type === "approval") {
                            return <ApprovalCard key={index} approval={part} onDecision={handleApproval} />;
                          }
                          const streaming = m === messages.at(-1) && m.role === "assistant" && runStatus === "running";
                          return <StreamingMarkdown key={index} text={part.text} streaming={streaming} />;
                        })}
                      </article>
                    );
                  })
                )}
                {showJump && (
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary"
                    style={{ position: "sticky", bottom: 12, float: "right" }}
                    onClick={jumpToLatest}
                  >
                    Jump to Latest
                  </button>
                )}
              </div>

              {dest === "droid" && voiceEnabled === "on" && !resources.estop_active && (
                <DroidVoice
                  baseUrl={baseUrl}
                  aiName={activeCharacter?.name || identity.ai_name || "Jaeger"}
                  sleeping={droidSleeping}
                  busy={sending}
                  reply={messages.at(-1)?.role === "assistant" ? messages.at(-1)?.content ?? "" : ""}
                  replyId={messages.at(-1)?.role === "assistant" ? messages.at(-1)?.id : undefined}
                  onCamera={setDroidPreview}
                  onTranscript={(text) => sendPrompt(text)}
                  onSleep={sleepDroid}
                  onWake={wakeDroid}
                />
              )}
              {topicNotice && <span role="status" className="jg-muted">{topicNotice}</span>}
              {queuedPrompts.length > 0 && (
                <div className="jg-queue-tray" role="region" aria-label="Queued messages">
                  <div className="jg-queue-head">
                    <span>Queued ({queuedPrompts.length}) — sends automatically when current turn finishes</span>
                  </div>
                  <ul className="jg-queue-list">
                    {queuedPrompts.map((item) => (
                      <li key={item.request_id} className="jg-queue-item">
                        <span className="jg-queue-text">{item.prompt}</span>
                        <div className="jg-queue-actions">
                          {sending && (
                            <button
                              type="button"
                              className="jg-btn jg-queue-btn"
                              onClick={() => void promoteQueuedToSteer(item.request_id)}
                            >
                              Steer now
                            </button>
                          )}
                          <button
                            type="button"
                            className="jg-btn jg-queue-btn"
                            aria-label={`Remove queued message ${item.prompt.slice(0, 32)}`}
                            onClick={() => void cancelQueuedPrompt(item.request_id)}
                          >
                            ×
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <form
                className={`jg-composer ${dragActive ? "is-drag-active" : ""}`}
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendPrompt(undefined, sending ? "queue" : "auto");
                }}
                onDragOver={(e) => {
                  if (e.dataTransfer.types.includes("Files")) {
                    e.preventDefault();
                    if (!dragActive) setDragActive(true);
                  }
                }}
                onDragLeave={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragActive(false);
                }}
                onDrop={(e) => {
                  setDragActive(false);
                  const all = Array.from(e.dataTransfer.files);
                  if (all.length) {
                    e.preventDefault();
                    void addMixedFiles(all);
                  }
                }}
              >
                <input
                  ref={anyFileInputRef}
                  type="file"
                  aria-label="Choose files or images to attach"
                  multiple
                  hidden
                  onChange={(e) => {
                    const picked = Array.from(e.target.files ?? []);
                    if (picked.length) void addMixedFiles(picked);
                    e.target.value = "";
                  }}
                />
                {(pendingImages.length > 0 || pendingFiles.length > 0) && (
                  <div className="jg-attachments-tray" aria-label="Pending attachments">
                    {pendingImages.length > 0 && (
                      <div className="jg-pending-images">
                        {pendingImages.map((src, i) => (
                          <span key={i} className="jg-pending-image">
                            <img src={src} alt={`attachment ${i + 1}`} />
                            <button
                              type="button"
                              className="jg-btn jg-attachment-remove"
                              aria-label={`Remove image attachment ${i + 1}`}
                              title="Remove"
                              onClick={() => setPendingImages((p) => p.filter((_, k) => k !== i))}
                            >
                              ×
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                    {pendingFiles.length > 0 && (
                      <div className="jg-pending-files">
                        {pendingFiles.map((f, i) => (
                          <span key={`${f.name}-${i}`} className="jg-pending-file" title={`${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB)`}>
                            <FileText size={13} aria-hidden="true" />
                            <span className="jg-pending-file-name">{f.name}</span>
                            <span className="jg-pending-file-size">{Math.max(1, Math.round(f.size / 1024))} KB</span>
                            <button
                              type="button"
                              className="jg-attachment-file-remove"
                              aria-label={`Remove file ${f.name}`}
                              title="Remove"
                              onClick={() => setPendingFiles((p) => p.filter((_, k) => k !== i))}
                            >
                              ×
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                <textarea
                  rows={dest === "chat" ? 2 : 1}
                  aria-describedby={suggested ? "jg-suggestion-hint" : undefined}
                  aria-label="Message Jaeger"
                  onPaste={(event) => {
                    const all = Array.from(event.clipboardData?.files ?? []);
                    if (all.length) {
                      event.preventDefault();
                      void addMixedFiles(all);
                    }
                  }}
                  onKeyDown={event => {
                    if (suggested && event.key === "Tab" && !event.shiftKey && !event.nativeEvent.isComposing) {
                      event.preventDefault(); acceptSuggestion(); return;
                    }
                    if (event.nativeEvent.isComposing || event.key !== "Enter" || event.shiftKey) return;
                    if (event.altKey) {
                      if (sending && (prompt.trim() || pendingImages.length || pendingFiles.length)) {
                        event.preventDefault();
                        void sendPrompt(undefined, "steer");
                      }
                      return;
                    }
                    if (sendShortcut !== "Enter" && !event.metaKey && !event.ctrlKey) return;
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }}
                  className="jg-input"
                  value={prompt}
                  ref={composerRef}
                  placeholder={
                    dragActive
                      ? "Drop files or images to attach…"
                      : sending
                        ? "Add a follow-up, drop files, or Alt+Enter to steer…"
                        : suggested || "Message Jaeger…"
                  }
                  onChange={(e) => setPrompt(e.target.value)}
                />
                {suggested && <button type="button" className="jg-accept-prediction" id="jg-suggestion-hint"
                  title="Insert question (Tab)" onClick={acceptSuggestion}>Ask this</button>}
                <div className="jg-composer-actions">
                  <button
                    type="button"
                    className="jg-btn"
                    aria-label="Attach files or images"
                    title="Attach files or images (or paste / drag & drop)"
                    onClick={() => anyFileInputRef.current?.click()}
                  >
                    <Plus aria-hidden="true" size={22} />
                  </button>
                  <details className="jg-run-info" onToggle={e => {if(e.currentTarget.open) void loadPicker();}} onKeyDown={e => {
                    if(e.key === "Escape"){const el=e.currentTarget; el.open=false; el.querySelector("summary")?.focus();}
                  }}>
                    <summary aria-label={`${modelName || "Model"} · ${effort} — Model and stream settings`}><span>{modelName || "Model"} · <span className="jg-effort-name">{effort}</span></span><ChevronDown size={14} aria-hidden="true"/></summary>
                    <div className="jg-run-popover jg-model-picker">
                    {pickerPage === "effort" ? <>
                      <strong className="jg-effort-name">{effort}</strong>
                      <button type="button" aria-label="Choose chat model" onClick={() => setPickerPage("models")}>{modelName || "Choose model"} ›</button>
                      <input type="range" min="0" max="2" step="1" aria-label="Thinking effort" aria-valuetext={effort} value={Math.max(0,levels.indexOf(effort))} disabled={pickerBusy}
                        onChange={e => void pick(levels[Number(e.target.value)],"effort")}/>
                      <div className="jg-effort-labels"><span>Low</span><span>Medium</span><span>High</span></div>
                    </> : <>
                      <button type="button" onClick={() => setPickerPage("effort")}>‹ Thinking effort</button>
                      <div className="jg-model-options" role="group" aria-label="Available models">
                        {models.map(m => <button key={m.id} type="button" aria-pressed={m.id === modelName} disabled={pickerBusy}
                          onClick={() => void pick(m.id,"model")}><span>{m.id}</span>{m.id === modelName && <span aria-hidden="true">✓</span>}</button>)}
                      </div>
                    </>}
                    {pickerError && <p role="alert">{pickerError}</p>}
                    <details className="jg-picker-details"><summary>Stream details</summary>
              <div className="jg-live-details" role="group" aria-label="Live stream details">
                <label><input type="checkbox" checked={liveReasoning} onChange={(event) => setLiveReasoning(event.target.checked)} /> Live reasoning</label>
                <label><input type="checkbox" checked={liveTools} onChange={(event) => setLiveTools(event.target.checked)} /> Live tool details</label>
              </div>
              {contextUsage === "on" && <ContextXrayBar
                usedTokens={estTokens}
                maxTokens={32768}
                hostTotalGb={resources.host_total_gb}
                hostAvailableGb={resources.host_available_gb}
                activeModel={health.model || activeModel}
              />}

                    </details></div>
                  </details>
                <div className="jg-approval-picker" ref={approvalMenuRef}>
                  <button
                    type="button"
                    className={`jg-approval-trigger ${approvalMode === "full_access" ? "is-full-access" : ""}`}
                    aria-haspopup="menu"
                    aria-expanded={approvalMenuOpen}
                    aria-label="Approval mode"
                    disabled={approvalModeBusy}
                    onClick={() => setApprovalMenuOpen((open) => !open)}
                  >
                    <span aria-hidden="true">
                      <ShieldCheck size={17} />
                    </span>
                    <span>{(APPROVAL_MODES.find((m) => m.id === approvalMode) ?? APPROVAL_MODES[1]).label}</span>
                    <span className="jg-approval-caret" aria-hidden="true">▾</span>
                  </button>
                  {approvalMenuOpen && (
                    <div className="jg-approval-popover" role="menu" aria-label="How should Jaeger actions be approved?">
                      <div className="jg-approval-popover-head">
                        <span>How should Jaeger actions be approved?</span>
                      </div>
                      {APPROVAL_MODES.map((opt) => {
                        const selected = approvalMode === opt.id;
                        const coreDisabled = health.profile === "core" && opt.id === "full_access";
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            role="menuitemradio"
                            aria-checked={selected}
                            disabled={approvalModeBusy || coreDisabled}
                            className={`jg-approval-option ${selected ? "is-selected" : ""} ${opt.id === "full_access" ? "is-warn" : ""}`}
                            onClick={() => void selectApprovalMode(opt.id)}
                          >
                            <span className="jg-approval-option-icon" aria-hidden="true">{opt.icon}</span>
                            <span className="jg-approval-option-copy">
                              <strong>{opt.label}</strong>
                              <small>{coreDisabled ? "Disabled in portable Jaeger Core profile" : opt.description}</small>
                            </span>
                            <span className="jg-approval-option-check" aria-hidden="true">{selected ? "✓" : ""}</span>
                          </button>
                        );
                      })}
                      {approvalModeError && <div className="jg-approval-error" role="alert">{approvalModeError}</div>}
                    </div>
                  )}
                </div>
                  {dest === "chat" && voiceEnabled === "on" && <button type="button" className={prompt || sending || pendingImages.length || pendingFiles.length ? "jg-btn jg-voice-shortcut" : "jg-btn jg-voice-shortcut jg-voice-idle"} aria-label="Open Droid voice" title="Open Droid voice" onClick={() => setDest("droid")}>{prompt || sending || pendingImages.length || pendingFiles.length ? <Mic size={19}/> : <AudioLines size={22}/>}</button>}
                  {sending ? (
                    <>
                      <button
                        type="button"
                        className="jg-btn"
                        disabled={!prompt.trim() || pendingImages.length > 0 || pendingFiles.length > 0 || historyState === "loading"}
                        title={pendingImages.length || pendingFiles.length
                          ? "Use Queue to send messages with attachments."
                          : "Inject into Jaeger's active run immediately (Alt+Enter)"}
                        onClick={() => void sendPrompt(undefined, "steer")}
                      >
                        Steer
                      </button>
                      <button
                        type="submit"
                        className="jg-btn jg-btn-primary"
                        disabled={(!prompt.trim() && pendingImages.length === 0 && pendingFiles.length === 0) || historyState === "loading"}
                        title="Queue to run next after current turn completes (Enter)"
                      >
                        Queue
                      </button>
                      <button
                        type="button"
                        className="jg-btn jg-btn-danger"
                        disabled={stopBusy}
                        title="Stop current run cleanly"
                        onClick={() => void stopActiveRun()}
                      >
                        <Square size={15} fill="currentColor" aria-hidden="true"/><span className="jg-visually-hidden">{stopBusy ? "Stopping…" : "Stop"}</span>
                      </button>
                    </>
                  ) : dest === "chat" && voiceEnabled === "on" && !prompt && !pendingImages.length && !pendingFiles.length ? null : (
                    <button
                      type="submit"
                      className="jg-btn jg-btn-primary"
                      disabled={(!prompt.trim() && pendingImages.length === 0 && pendingFiles.length === 0) || historyState !== "ready"}
                    >
                      <ArrowUp size={20} aria-hidden="true"/><span className="jg-visually-hidden">Send</span>
                    </button>
                  )}
                </div>
              </form>
            </div>

            </div>
          </div>

        <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading…</div>}>
        {dest === "feed" && (
          <FeedPage
            baseUrl={baseUrl}
            onPromotedToCreator={() => {
              void fetchJson(`${baseUrl}/v1/youtube/episodes`).then((d) => setEpisodes(d.episodes ?? []));
            }}
          />
        )}

        {dest === "creator" && (
          <CreatorPage
            baseUrl={baseUrl}
            episodes={episodes}
            mediaArchive={mediaArchive}
            onEpisodeSaved={episode => {
              const record = episode as (typeof episodes)[number];
              setEpisodes(current => current.some(item => item.episode_id === record.episode_id)
                ? current.map(item => item.episode_id === record.episode_id ? record : item)
                : [record, ...current]);
              void refreshEpisodes();
            }}
          />
        )}

        {dest === "research" && <ResearchPage baseUrl={baseUrl} />}

        {dest === "tasks" && (
          <TasksPage baseUrl={baseUrl} workflows={workflows} onWorkflowsChange={setWorkflows} />
        )}

        {dest === "youtube" && (
          <YouTubePage
            baseUrl={baseUrl}
            episodes={episodes}
            onEpisodesChange={(next) => setEpisodes(next as typeof episodes)}
          />
        )}

        {dest === "studio" && (
          <div className="jg-content jg-workspace-page">
            <StudioTimeline
              projectTitle={episodes[0] ? `YouTube Studio · ${episodes[0].title}` : "Media Studio"}
              clips={episodes[0]?.timeline_clips ?? []}
              onDryRun={() => void runSafeDryRun()}
              dryRunBusy={dryRunBusy}
            />
            {(dryRunResult || dryRunError) && (
              <div className="jg-card jg-glass-card" role={dryRunError ? "alert" : "status"}>
                {dryRunError || <><strong>Safe-Mode Dry-Run Result:</strong> <span className="jg-muted">{dryRunResult}</span></>}
              </div>
            )}
          </div>
        )}

        {dest === "media" && <MediaPage items={mediaArchive} />}

        {dest === "office" && (
          <OfficeWorkspace
            baseUrl={baseUrl}
            showFloorplan={!new URLSearchParams(location.search).has("foundation")}
            onOpenChat={() => setDest("chat")}
            onOpenWorkflows={() => setDest("tasks")}
            onOpenDroid={() => setDest("droid")}
          />
        )}

        {dest === "tools" && <ToolsPage baseUrl={baseUrl} />}

        {dest === "skills" && <SkillsPage skills={skills} />}

        {dest === "integrations" && (
          <IntegrationsPage baseUrl={baseUrl} servers={mcpServers} onServersChange={setMcpServers} />
        )}

        {dest === "goals" && (
          <GoalsPage baseUrl={baseUrl} goals={goals} onGoalsChange={setGoals} />
        )}

        {dest === "memory" && (
          <MemoryPage
            baseUrl={baseUrl}
            learning={learning}
            facts={facts}
            onLearningChange={setLearning}
            onFactsChange={setFacts}
          />
        )}

        {dest === "settings" && (
          <SettingsWorkspace baseUrl={baseUrl} sessionId={activeSessionId}
            appearance={{ mode, theme, setMode: setAppearanceMode }}
            estop={{ active: Boolean(resources.estop_active), busy: estopBusy, toggle: toggleEstop }}
            idleLife={{ active: Boolean(resources.idle_life_enabled), busy: idleLifeBusy, toggle: toggleIdleLife }}
            panels={{
            General: (<div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>32 GB Apple Silicon Governor & Body Controls</h3>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
                <span className="jg-pill">Host: {resources.host_available_gb ?? "?"} / {resources.host_total_gb ?? 32} GB free</span>
                <span className="jg-pill">Idle Minecraft: {resources.idle_life_status ?? "ready"}</span>
                <span className="jg-pill">Cognitive Mode: {liveCogMode}</span>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button type="button" className="jg-btn" disabled={idleLifeBusy} onClick={() => void toggleIdleLife()}>
                  {resources.idle_life_enabled ? "Pause Idle Minecraft Life" : "Allow Idle Minecraft Life"}
                </button>
                <button
                  type="button"
                  className={`jg-btn ${resources.estop_active ? "jg-btn-danger" : ""}`}
                  disabled={estopBusy}
                  onClick={() => void toggleEstop()}
                >
                  {resources.estop_active ? "Release Emergency Stop" : "Trigger Emergency Stop"}
                </button>
              </div>
            </div>),
            Profile: (<div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>Digital Counterpart Identity (User-Owned)</h3>
              <form
                style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  const r = await fetch(`${baseUrl}/v1/identity`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ ai_name: idAiName.trim() || "Jaeger", owner_name: idOwnerName.trim() || "Owner" }),
                  });
                  if (r.ok) {
                    const d = await r.json();
                    setIdentity(d.identity ?? {});
                    setIdSavedMsg(`Saved (${d.identity?.ai_name} · ${d.identity?.owner_name})`);
                  }
                }}
              >
                <input className="jg-input" style={{ maxWidth: 200 }} placeholder="AI Name (e.g. ARES)" value={idAiName} onChange={(e) => setIdAiName(e.target.value)} />
                <input className="jg-input" style={{ maxWidth: 200 }} placeholder="Owner Name" value={idOwnerName} onChange={(e) => setIdOwnerName(e.target.value)} />
                <button type="submit" className="jg-btn jg-btn-primary">Save Identity</button>
                <button type="button" className="jg-btn" onClick={() => setAwakeningOpen(true)}>Run Day-1 Setup Wizard</button>
                {identity.active_character_id && <span className="jg-pill">Character: {identity.active_character_id}</span>}
                {idSavedMsg && <span className="jg-muted">{idSavedMsg}</span>}
              </form>
            </div>),
            Avatar: (<div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>VR Avatar Studio (VRM 0.x / 1.0, GLB, 2D Character)</h3>
              <p className="jg-muted" style={{ margin: 0 }}>
                Upload a <code>.vrm</code>, <code>.glb</code>, or 2D character portrait. 3D VRM models automatically use studio 3-point lighting, relaxed stance, auto-blink, eye-tracking saccades, and Kokoro lip-sync.
              </p>
              <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <input
                  type="file"
                  aria-label="Upload avatar VRM, GLB, or portrait image"
                  accept=".vrm,.glb,.png,.webp,.jpg,.jpeg"
                  disabled={avatarUploadBusy}
                  onChange={(e) => {
                    const f = e.currentTarget.files?.[0];
                    e.currentTarget.value = "";
                    if (f) void handleAvatarUpload(f);
                  }}
                />
                <button type="button" className="jg-btn" onClick={() => void triggerAvatarVisemeTest()}>
                  Test Kokoro Viseme Sync
                </button>
                {avatarUploadMsg && <span className="jg-muted" role="status">{avatarUploadMsg}</span>}
              </div>
            </div>),
            Appearance: <div className="jg-card jg-settings-row"><label htmlFor="jg-settings-theme">Color theme</label>
              <select className="jg-input" id="jg-settings-theme" value={theme} onChange={e => setAppearanceMode(e.target.value === "dark" ? "Dark" : "Light")}>
                <option value="light">Light</option><option value="dark">Dark</option>
              </select></div>,
            Models: modelPanel,
            Connections: <div className="jg-card jg-settings-row"><span>Connected tools and MCP servers</span>
              <button type="button" className="jg-btn" onClick={() => setDest("integrations")}>Manage connections</button></div>,
          }} />
        )}

        {dest === "models" && modelPanel}
        </Suspense>

      </main>

      <aside
        id="jg-right-sidebar"
        className="jg-ushell__right"
        aria-label="Workspace inspector"
        hidden={!rightSidebarOpen}
      >
        <button type="button" className="jg-ushell__drawer-close" aria-label="Close right sidebar"
            onClick={() => { setRightSidebarOpen(false); document.querySelector<HTMLButtonElement>('[aria-controls="jg-right-sidebar"]')?.focus(); }}>×</button>
        <div className="jg-tabs-inline" role="tablist" aria-label="Right sidebar panels">
          <button
            type="button"
            role="tab"
            aria-selected={rightSidebarTab === "inspector"}
            data-active={rightSidebarTab === "inspector"}
            onClick={() => setRightSidebarTab("inspector")}
          >
            Inspector
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={rightSidebarTab === "avatar"}
            data-active={rightSidebarTab === "avatar"}
            onClick={() => setRightSidebarTab("avatar")}
          >
            Avatar
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={rightSidebarTab === "mind"}
            data-active={rightSidebarTab === "mind"}
            onClick={() => setRightSidebarTab("mind")}
          >
            Mind
          </button>
        </div>

        {rightSidebarTab === "inspector" && (
          <div className="jg-right-inspector">
            <label className="jg-ushell__search">
              <svg width="14" height="14" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                <circle cx="8" cy="8" r="5" />
                <path d="M12 12l3.5 3.5" strokeLinecap="round" />
              </svg>
              <input
                type="search"
                aria-label="Search tabs, tools, tasks and more"
                placeholder="Search tabs, tools, tasks and more"
                value={rightSearch}
                onChange={(event) => setRightSearch(event.target.value)}
              />
            </label>

            {matchingDestinations.length > 0 && (
              <div className="jg-right-section">
                <div className="jg-right-section-head">
                  <span>Matching Tabs</span>
                  <span className="jg-pill">{matchingDestinations.length}</span>
                </div>
                <div className="jg-right-list">
                  {matchingDestinations.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className="jg-ushell__row"
                      onClick={() => {
                        setDest(item.id);
                        setRightSearch("");
                      }}
                    >
                      <span>{item.label}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="jg-right-section">
              <button
                type="button"
                className="jg-right-action"
                aria-expanded={sideQuestionOpen}
                onClick={() => setSideQuestionOpen((open) => !open)}
              >
                <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
                  <path d="M3 4.5A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5v6A1.5 1.5 0 0 1 13.5 12H7l-3 2.5V12H4.5A1.5 1.5 0 0 1 3 10.5v-6Z" />
                </svg>
                <span>Side Question</span>
              </button>
              {sideQuestionOpen && (
                <form
                  className="jg-right-side-question"
                  onSubmit={(event) => {
                    event.preventDefault();
                    const text = sideQuestionDraft.trim();
                    if (!text) return;
                    setDest("chat");
                    setSideQuestionDraft("");
                    setSideQuestionOpen(false);
                    void sendPrompt(text);
                  }}
                >
                  <input
                    className="jg-input"
                    aria-label="Ask a side question"
                    placeholder="Ask Jaeger a quick side question…"
                    value={sideQuestionDraft}
                    onChange={(event) => setSideQuestionDraft(event.target.value)}
                  />
                  <button
                    type="submit"
                    className="jg-btn jg-btn-primary"
                    disabled={!sideQuestionDraft.trim() || sending || historyState !== "ready"}
                  >
                    Ask
                  </button>
                </form>
              )}
            </div>

            <div className="jg-right-section">
              <div className="jg-right-section-head">
                <span>Background Tasks</span>
                <span className="jg-pill">{backgroundTaskCount}</span>
              </div>
              <div className="jg-right-list">
                {sending && (
                  <button
                    type="button"
                    className="jg-right-task-row"
                    onClick={() => {
                      setDest("chat");
                      jumpToLatest();
                    }}
                  >
                    <span className="jg-right-task-icon is-running" aria-hidden="true" />
                    <span className="jg-right-task-name">Active conversation turn ({runStatus})</span>
                  </button>
                )}
                {filteredWorkflows.map((wf) => (
                  <button
                    key={wf.run_id}
                    type="button"
                    className="jg-right-task-row"
                    onClick={() => setDest("tasks")}
                  >
                    <span className="jg-right-task-icon" aria-hidden="true" />
                    <span className="jg-right-task-name">{wf.name}</span>
                    <span className="jg-pill">{wf.status}</span>
                  </button>
                ))}
                {filteredToolTasks.map((task) => (
                  <button
                    key={task.id}
                    type="button"
                    className="jg-right-task-row"
                    onClick={() => {
                      setDest("chat");
                      if (task.recordId !== undefined) jumpToTopic(task.recordId);
                    }}
                  >
                    <span
                      className={`jg-right-task-icon ${task.status === "running" ? "is-running" : ""}`}
                      aria-hidden="true"
                    />
                    <span className="jg-right-task-name">{task.toolName}</span>
                    <span className="jg-muted">
                      {task.durationMs !== undefined ? `${task.durationMs}ms` : task.status}
                    </span>
                  </button>
                ))}
                {backgroundTaskCount === 0 && (
                  <p className="jg-muted" style={{ margin: "4px 6px" }}>
                    {rightQuery ? "No matching background tasks." : "No recent background tasks yet."}
                  </p>
                )}
              </div>
            </div>

            <div className="jg-card jg-right-summary">
              <div className="jg-right-summary-row">
                <span className="jg-muted">Model</span>
                <strong>{health.model || activeModel || "—"}</strong>
              </div>
              <div className="jg-right-summary-row">
                <span className="jg-muted">Memory</span>
                <strong>
                  {resources.host_available_gb !== undefined && resources.host_total_gb !== undefined
                    ? `${resources.host_available_gb.toFixed(1)}/${resources.host_total_gb.toFixed(0)} GB free`
                    : "—"}
                </strong>
              </div>
              <div className="jg-right-summary-row">
                <span className="jg-muted">Mind Loop</span>
                <strong>{liveCogMode}</strong>
              </div>
              <div className="jg-right-summary-row">
                <span className="jg-muted">Droid</span>
                <button type="button" className="jg-btn-ghost" onClick={() => setDest("droid")}>
                  {droidSleeping ? "Asleep (Parked)" : "Awake"}
                </button>
              </div>
            </div>
          </div>
        )}

        {rightSidebarTab === "avatar" && (
          <>
            <label>
              Character
              <select
                className="jg-input"
                value={characterId}
                disabled={!identityLoaded || characterPending}
                onChange={(event) => void selectCharacter(event.target.value)}
              >
                <option value="">Default identity</option>
                {characters.map((character) => (
                  <option key={character.character_id} value={character.character_id}>{characterLabel(character)}</option>
                ))}
              </select>
            </label>
            {characterError && <div role="alert">{characterError}</div>}
            <AvatarStage
              name={activeCharacter?.name || avatarRec.avatar?.display_name || "Jaeger"}
              mode={avatarMode}
              modelUrl={avatarModelUrl}
              imageUrl={characterPortrait || avatarImageUrl}
              videoUrl={truthClip}
              emotion={liveEmotion}
              cognitiveMode={liveCogMode}
              focusText={cognition.focus || "Aware & standing by"}
              amplitude={avatarRec.live?.amplitude ?? 0}
              visemes={visemes}
            />
            <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: 12.5 }}>Expression & Lip-Sync</strong>
                <button type="button" className="jg-btn-ghost" onClick={() => void triggerAvatarVisemeTest()}>
                  Test Lip-Sync
                </button>
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                {EMOTION_OPTIONS.map((em) => (
                  <button
                    key={em}
                    type="button"
                    className="jg-btn-ghost"
                    onClick={() => void setAvatarEmotion(em)}
                  >
                    {em}
                  </button>
                ))}
              </div>
            </div>
          </>
        )}

        {rightSidebarTab === "mind" && (
          <MindAutonomyPanel
            baseUrl={baseUrl}
            liveCogMode={liveCogMode}
            focusText={cognition.focus || "Observing"}
            tickCount={cognition.tick_count ?? 0}
            idleLifeStatus={resources.idle_life_status || "ready"}
            preemptionCount={resources.preemption_count ?? 0}
            estopActive={Boolean(resources.estop_active)}
            onOpenTasks={() => setDest("tasks")}
            onOpenGoals={() => setDest("goals")}
          />
        )}
      </aside>
    </div>
  );
}
