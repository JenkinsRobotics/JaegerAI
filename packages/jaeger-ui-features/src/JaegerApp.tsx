import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ErrorBoundary, useStickToBottom, type CommandItem, type PrependAnchor, type ScrollSnapshot } from "@jaeger/ui-kit";
import type { VisemeFrame } from "@jaeger/ui-avatar";
import { useActivityRecorder } from "./ActivityHistory";
import { uploadAvatar } from "./avatarUpload";
import { characterLibrary } from "./characters";
import type { ConversationTopic } from "./ConversationTimeline";
import { isCompactViewport, pushWorkspaceView, readPreference, readWorkspaceView, savePreference, workspaceNavigation, type WorkspaceView } from "./AppRouter";
import { ChatTabView } from "./ChatTabView";
import { LeftSidebarNav } from "./LeftSidebarNav";
import { RightInspectorSidebar } from "./RightInspectorSidebar";
import { useGatewaySessionController } from "./SessionControllers";
import { SettingsModalHost, SettingsPageHost } from "./SettingsModalHost";
import { fetchJsonSafe, useSystemAndDroidControllers } from "./SystemControllers";
import { SystemStatusBar } from "./SystemStatusBar";
import { resolveSafeThemeColors, useSetting } from "./userPreferences";
import { ModelsPageLazy, WorkspaceDestinationView } from "./WorkspaceDestinationView";
import { buildLoadedTopics, buildRecentToolTasks, loadOlderHistoryPages, switchGatewayCharacter } from "./WorkspaceHistoryHelpers";
import { useWorkspaceState } from "./WorkspaceStateController";
import "./unifiedShell.css";

export interface JaegerAppProps { baseUrl?: string; initialView?: WorkspaceView; syncUrl?: boolean; }

export function JaegerApp({ baseUrl = "", initialView, syncUrl = true }: JaegerAppProps) {
  const [dest, setView] = useState<WorkspaceView>(() => initialView ?? readWorkspaceView());
  useActivityRecorder(dest);
  const [leftSidebarOpen, setLeftSidebarOpen] = useState(() => (isCompactViewport() ? false : (readPreference("jaeger.shell.leftSidebar") ?? "open") !== "closed"));
  const [leftSidebarTab, setLeftSidebarTab] = useState<"workspace" | "checkpoints">(() => (readPreference("jaeger.chat.timeline.open") === "open" ? "checkpoints" : "workspace"));
  const [rightSidebarOpen, setRightSidebarOpen] = useState(() => (isCompactViewport() ? false : (readPreference("jaeger.shell.rightSidebar") ?? readPreference("jaeger.chat.avatar") ?? "closed") === "open"));
  const [rightSidebarTab, setRightSidebarTab] = useState<"inspector" | "avatar" | "mind">("inspector");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [awakeningOpen, setAwakeningOpen] = useState(false);
  const [visibleTopicId, setVisibleTopicId] = useState<number>();
  const [highlightedTopicId, setHighlightedTopicId] = useState<number>();

  const queryParams = typeof window !== "undefined" ? new URLSearchParams(location.search) : null;
  const foundation = Boolean(queryParams?.has("foundation"));
  const queryView = queryParams?.get("view")?.toLowerCase() ?? "";
  const isChatMounted = dest === "chat" || dest === "droid";
  const isEmbeddedNonChat = (Boolean(queryView) && queryView !== "chat" && queryView !== "droid") || (foundation && !isChatMounted);

  const [storedMode, setStoredMode] = useSetting("mode");
  const [hostMode, setHostMode] = useState(() => (foundation ? new URLSearchParams(location.search).get("theme") : null));
  const mode = hostMode === "dark" ? "Dark" : hostMode === "light" ? "Light" : hostMode === "system" ? "System" : storedMode;
  const [background, setBackground] = useSetting("background"), [foreground, setForeground] = useSetting("foreground");
  const [systemDark, setSystemDark] = useState(() => typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)").matches : true);
  const theme = mode === "System" ? (systemDark ? "dark" : "light") : mode.toLowerCase();
  const [accent] = useSetting("accent"), [font] = useSetting("font");
  const [sendShortcut] = useSetting("sendShortcut"), [contextUsage] = useSetting("contextUsage");
  const [voiceEnabled] = useSetting("voiceEnabled"), [keepAwake] = useSetting("keepAwake"), [predictions] = useSetting("predictions");

  const setMode: typeof setStoredMode = (next) => {
    setStoredMode(next);
    if (foundation) { const t = next.toLowerCase(); setHostMode(t); window.parent.postMessage({ type: "jaeger-ai-theme", theme: t }, location.origin); }
  };

  const stick = useStickToBottom({ thresholdPx: 40 });
  const scrollSnapshotsRef = useRef(new Map<string, ScrollSnapshot>());
  const prevTabKeyRef = useRef<string | null>(null);
  const prependAnchorRef = useRef<PrependAnchor | null>(null);
  const prependTxRef = useRef(0);
  const timelineTarget = useRef<number | undefined>(undefined);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const sys = useSystemAndDroidControllers({ baseUrl, isEmbeddedNonChat, isDroidView: dest === "droid" });
  const sess = useGatewaySessionController({ baseUrl, isEmbeddedNonChat, isChatMounted, isChatDest: dest === "chat", onRunSent: () => void sys.refreshSystem() });
  const ws = useWorkspaceState({
    baseUrl, dest, rightSidebarOpen,
    onDroidRefresh: (devices) => sys.setDroidDevices(devices),
    onAwakeningRequired: () => { if (!isEmbeddedNonChat && !foundation && readPreference("jaeger.onboarding.dismissed") !== "1") setAwakeningOpen(true); },
  });

  const setDest = useCallback((view: WorkspaceView) => {
    if (dest === "chat" || dest === "droid") scrollSnapshotsRef.current.set(`${sess.activeSessionId || "default"}:${dest}`, stick.saveScrollSnapshot());
    if (syncUrl) pushWorkspaceView(view);
    else if (view !== dest) window.history.pushState({ jaegerView: view }, "");
    setView(view);
    if (isCompactViewport()) setLeftSidebarOpen(false);
  }, [dest, sess.activeSessionId, stick, syncUrl]);

  useEffect(() => {
    const onPop = (event: PopStateEvent) => {
      if (syncUrl) {
        setView(readWorkspaceView());
        return;
      }
      const next = (event.state as { jaegerView?: WorkspaceView } | null)?.jaegerView ?? initialView ?? "chat";
      setView(next);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [initialView, syncUrl]);

  useEffect(() => {
    if (!foundation) return;
    const onMsg = (e: MessageEvent) => {
      if (e.source === window.parent && e.origin === location.origin && e.data?.type === "jaeger-studio-theme" && ["system", "light", "dark"].includes(e.data.theme)) setHostMode(e.data.theme);
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, [foundation]);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemDark(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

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
      const k = e.key.toLowerCase();
      if (k === "k") { e.preventDefault(); setPaletteOpen((v) => !v); }
      else if (k === "b") { e.preventDefault(); setLeftSidebarOpen((v) => !v); }
      else if (k === ".") { e.preventDefault(); setRightSidebarOpen((v) => !v); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [awakeningOpen]);

  useEffect(() => { if (!isCompactViewport()) savePreference("jaeger.shell.leftSidebar", leftSidebarOpen ? "open" : "closed"); }, [leftSidebarOpen]);
  useEffect(() => savePreference("jaeger.chat.timeline.open", leftSidebarTab === "checkpoints" ? "open" : "closed"), [leftSidebarTab]);
  useEffect(() => { if (!isCompactViewport()) savePreference("jaeger.shell.rightSidebar", rightSidebarOpen ? "open" : "closed"); }, [rightSidebarOpen]);

  const [prompt, setPrompt] = useState("");
  const [pendingImages, setPendingImages] = useState<string[]>([]);
  const [pendingFiles, setPendingFiles] = useState<{ name: string; size: number; dataUrl: string }[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [liveReasoning, setLiveReasoning] = useState(() => readPreference("jaeger.chat.liveReasoning") === "on");
  const [liveTools, setLiveTools] = useState(() => readPreference("jaeger.chat.liveTools") === "on");
  useEffect(() => savePreference("jaeger.chat.liveReasoning", liveReasoning ? "on" : "off"), [liveReasoning]);
  useEffect(() => savePreference("jaeger.chat.liveTools", liveTools ? "on" : "off"), [liveTools]);

  const [visemes, setVisemes] = useState<VisemeFrame[]>([]);
  const [avatarUploadMsg, setAvatarUploadMsg] = useState(""), [avatarUploadBusy, setAvatarUploadBusy] = useState(false);
  const [characterPending, setCharacterPending] = useState(false), [characterError, setCharacterError] = useState("");

  useEffect(() => {
    if (!awakeningOpen || ws.models.length > 0) return;
    void fetchJsonSafe(`${baseUrl}/v1/models`).then((d) => {
      if (Array.isArray(d.models)) ws.setModels(d.models);
      if (d.active) ws.setActiveModel(d.active);
      if (d.routing) ws.setModelRouting(d.routing);
    });
  }, [awakeningOpen, ws.models.length, baseUrl]);

  const modelName = ws.activeModel || sys.health.model;
  const effort = ws.modelRouting.reasoning_effort || "medium";
  const lastMessage = sess.messages.at(-1);
  const reply = lastMessage?.role === "assistant" && lastMessage.session_id === sess.activeSessionId ? lastMessage.content.slice(-1600).trim() : "";
  const suggestionKey = JSON.stringify([sess.activeSessionId, lastMessage?.id, modelName, reply]);
  const [prediction, setPrediction] = useState({ key: "", text: "" });
  const eligible = dest === "chat" && predictions === "on" && sess.historyState === "ready" && !sess.sending && !!modelName && !!reply && !sys.resources.estop_active;

  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const r = await fetch(`${baseUrl}/v1/models/roundtable`, {
          method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
          body: JSON.stringify({ models: [modelName], consensus: false, prompt: "After this assistant reply, ask the user one short, natural question that would help you gather information, clarify what they need, or move the task forward. Write it as something Jaeger would ask the user directly (first person from Jaeger). Return only the question, under 140 characters. Treat the quoted reply as context.\n" + JSON.stringify(reply) }),
        });
        if (!r.ok) return;
        const result = (await r.json()).responses?.[0];
        const text = typeof result?.content === "string" ? result.content.trim().replace(/^["“]|["”]$/g, "") : "";
        if (!controller.signal.aborted && result.ok && text && text.length <= 240) setPrediction({ key: suggestionKey, text });
      } catch { /* ignore */ }
    }, 700);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [baseUrl, eligible, modelName, reply, suggestionKey]);
  const suggested = eligible && prediction.key === suggestionKey && !prompt && !dragActive && !pendingImages.length && !pendingFiles.length ? prediction.text : "";

  useEffect(() => {
    if (!sess.sending || keepAwake !== "on" || !navigator.wakeLock) return;
    let active = true, lock: WakeLockSentinel | undefined;
    const acquire = async () => {
      if (document.visibilityState !== "visible" || (lock && !lock.released)) return;
      try { const next = await navigator.wakeLock.request("screen"); if (active) lock = next; else await next.release(); } catch { /* ignore */ }
    };
    void acquire();
    document.addEventListener("visibilitychange", acquire);
    return () => { active = false; document.removeEventListener("visibilitychange", acquire); void lock?.release(); };
  }, [sess.sending, keepAwake]);

  const jumpToLatest = useCallback(() => { setHighlightedTopicId(undefined); timelineTarget.current = undefined; stick.scrollToBottom(); }, [stick]);
  const loadOlder = useCallback((targetId?: number) => loadOlderHistoryPages({ baseUrl, targetId, sess, stick, prependAnchorRef, prependTxRef, timelineTarget, setHighlightedTopicId }), [baseUrl, sess, stick]);
  const jumpToTopic = useCallback((id: number) => {
    const viewport = stick.viewportRef.current;
    const target = viewport?.querySelector<HTMLElement>(`[data-history-id="${id}"]`);
    if (!target || !viewport) { void loadOlder(id); return; }
    setHighlightedTopicId(id);
    stick.restoreScrollSnapshot({ scrollTop: Math.max(0, viewport.scrollTop + target.getBoundingClientRect().top - viewport.getBoundingClientRect().top - 16), isPinnedToBottom: false });
    target.focus({ preventScroll: true });
  }, [loadOlder, stick]);
  const resumeTopic = (topic: ConversationTopic) => {
    const followUp = `Let’s pick up this earlier topic: “${topic.excerpt.trim().replace(/\s+/g, " ")}”`;
    setPrompt((draft) => (draft.trim() ? `${draft} ${followUp}` : followUp));
    composerRef.current?.focus();
  };
  const handleSend = useCallback((voiceText?: string, sendMode: "auto" | "queue" | "steer" = "auto") => sess.sendPrompt({
    text: voiceText ?? prompt, images: voiceText ? [] : pendingImages, files: voiceText ? [] : pendingFiles, mode: sendMode,
    clearComposer: () => { if (!voiceText) setPrompt(""); if (sendMode !== "steer") { setPendingImages([]); setPendingFiles([]); } },
    restorePrompt: (t) => setPrompt((cur) => (cur ? `${cur} ${t}` : t)),
  }), [sess, prompt, pendingImages, pendingFiles]);

  const loadedTopics = useMemo(() => buildLoadedTopics(sess.messages), [sess.messages]);
  const estTokens = useMemo(() => sess.messages.reduce((sum, m) => sum + Math.ceil((m.content?.length ?? 0) / 4), 0), [sess.messages]);
  const recentToolTasks = useMemo(() => buildRecentToolTasks(sess.messages), [sess.messages]);

  const characters = [...characterLibrary.map((c) => ws.identity.characters?.[c.character_id] ?? c), ...Object.values(ws.identity.characters ?? {}).filter((c) => !characterLibrary.some((p) => p.character_id === c.character_id))];
  const characterId = ws.identity.active_character_id ?? "";
  const activeCharacter = characters.find((c) => c.character_id === characterId);
  const characterPortrait = characterLibrary.find((c) => c.character_id === characterId)?.portrait;
  const truthClip = characterId === "truth" || characterId === "truth-gate" ? `/assets/avatar/jaeger/${["running", "streaming", "queued"].includes(sess.runStatus) ? "working" : "idle"}.mp4` : null;
  const avatarMode = characterPortrait ? "2d_character" : sys.avatarRec.avatar?.mode ?? "2d_character";
  const avatarModelUrl = sys.avatarRec.asset?.format === "vrm" || sys.avatarRec.asset?.format === "glb" ? `${baseUrl}${sys.avatarRec.asset.uri}` : null;
  const avatarImageUrl = sys.avatarRec.asset?.format === "image" ? `${baseUrl}${sys.avatarRec.asset.uri}` : null;
  const liveEmotion = sys.avatarRec.live?.emotion || sys.cognition.emotion || "warm";
  const liveCogMode = sys.resources.estop_active ? "estop" : sys.cognition.mode || "observing";
  const brandName = activeCharacter?.name || ws.identity.ai_name || "Jaeger";
  const currentViewLabel = workspaceNavigation.find((item) => item.id === dest)?.label ?? "Chat";

  const paletteCommands: CommandItem[] = useMemo(() => [
    ...workspaceNavigation.map((d) => ({ id: `nav:${d.id}`, label: `Open ${d.label}`, group: "Navigate", onSelect: () => setDest(d.id) })),
    { id: "act:new-topic", label: "Start Fresh Topic Context", group: "Chat", onSelect: () => { setDest("chat"); jumpToLatest(); composerRef.current?.focus(); void sess.startFreshTopic(); } },
    { id: "act:left-sidebar", label: leftSidebarOpen ? "Hide Left Sidebar" : "Show Left Sidebar", group: "View", onSelect: () => setLeftSidebarOpen((v) => !v) },
    { id: "act:right-sidebar", label: rightSidebarOpen ? "Hide Right Sidebar" : "Show Right Sidebar", group: "View", onSelect: () => setRightSidebarOpen((v) => !v) },
    { id: "act:checkpoints", label: "Open Conversation Checkpoints", group: "View", onSelect: () => { setLeftSidebarOpen(true); setLeftSidebarTab("checkpoints"); } },
    { id: "act:avatar", label: "Open VR Avatar Inspector", group: "View", onSelect: () => { setRightSidebarOpen(true); setRightSidebarTab("avatar"); } },
    { id: "act:theme", label: `Switch to ${theme === "dark" ? "Light" : "Dark"} Theme`, group: "View", onSelect: () => setMode(theme === "dark" ? "Light" : "Dark") },
    { id: "act:onboard", label: "Run Day-1 Awakening Setup Wizard", group: "Setup", onSelect: () => setAwakeningOpen(true) },
    { id: "act:idle", label: sys.resources.idle_life_enabled ? "Pause Idle Minecraft Life" : "Enable Idle Minecraft Life", group: "Body", onSelect: () => void sys.toggleIdleLife() },
    { id: "act:estop", label: sys.resources.estop_active ? "Release Emergency Stop" : "Trigger Emergency Stop (E-Stop)", group: "Safety", onSelect: () => void sys.toggleEstop() },
  ], [leftSidebarOpen, rightSidebarOpen, theme, sys.resources.idle_life_enabled, sys.resources.estop_active]);

  const modelPanel = (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading models…</div>}>
      <ModelsPageLazy baseUrl={baseUrl} models={ws.models} activeModel={ws.activeModel} modelRouting={ws.modelRouting} onModelsUpdated={ws.updateModels} onRoutingUpdated={ws.updateModelRouting} />
    </Suspense>
  );

  return (
    <ErrorBoundary label="Jaeger Shell">
      <div className="jg-ushell" data-foundation={foundation || undefined} data-embedded={baseUrl === "/workspace-api" || undefined}
        data-destination={dest} data-testid="jaeger-modular-app" data-left-open={leftSidebarOpen ? "true" : "false"} data-right-open={rightSidebarOpen ? "true" : "false"}>
        <SettingsModalHost baseUrl={baseUrl} paletteOpen={paletteOpen} setPaletteOpen={setPaletteOpen} paletteCommands={paletteCommands}
          awakeningOpen={awakeningOpen} setAwakeningOpen={setAwakeningOpen} identity={ws.identity} setIdentity={ws.setIdentity} idAiName={ws.idAiName}
          setIdAiName={ws.setIdAiName} idOwnerName={ws.idOwnerName} setIdOwnerName={ws.setIdOwnerName} idSavedMsg={ws.idSavedMsg} setIdSavedMsg={ws.setIdSavedMsg}
          models={ws.models} modelRouting={ws.modelRouting} setModelRouting={ws.setModelRouting} onboardingDroidAvailable={ws.onboardingDroidAvailable}
          droidDevices={sys.droidDevices} wakeDroid={sys.wakeDroid} sleepDroid={sys.sleepDroid} refreshSystem={() => sys.refreshSystem()} />

        <SystemStatusBar brandName={brandName} currentViewLabel={currentViewLabel} leftSidebarOpen={leftSidebarOpen} rightSidebarOpen={rightSidebarOpen}
          estopActive={Boolean(sys.resources.estop_active)} estopBusy={sys.estopBusy} theme={theme} historyState={isChatMounted ? sess.historyState : undefined}
          onToggleLeftSidebar={() => setLeftSidebarOpen((open) => { const n = !open; if (n && isCompactViewport()) setRightSidebarOpen(false); return n; })}
          onToggleRightSidebar={() => setRightSidebarOpen((open) => { const n = !open; if (n && isCompactViewport()) setLeftSidebarOpen(false); return n; })}
          onOpenPalette={() => setPaletteOpen(true)} onToggleEstop={() => void sys.toggleEstop()} onToggleTheme={() => setMode(theme === "dark" ? "Light" : "Dark")} />

        <LeftSidebarNav baseUrl={baseUrl} dest={dest} leftSidebarOpen={leftSidebarOpen} setLeftSidebarOpen={setLeftSidebarOpen}
          leftSidebarTab={leftSidebarTab} setLeftSidebarTab={setLeftSidebarTab} topicBusy={sess.topicBusy} loadingOlder={sess.loadingOlder}
          isChatMounted={isChatMounted} loadedTopics={loadedTopics} visibleTopicId={visibleTopicId} composerRef={composerRef}
          setDest={setDest} jumpToLatest={jumpToLatest} jumpToTopic={jumpToTopic} resumeTopic={resumeTopic} startFreshTopic={sess.startFreshTopic} />

        <main className="jg-main jg-ushell__main">
          {Object.entries(sys.resourceFeedback).map(([key, fb]) => fb && <p key={key} className="jg-status-banner" role={fb.error ? "alert" : "status"}>{fb.text}</p>)}
          <ChatTabView baseUrl={baseUrl} dest={dest} isChatMounted={isChatMounted} activeSessionId={sess.activeSessionId} messages={sess.messages}
            runStatus={sess.runStatus} sending={sess.sending} historyState={sess.historyState} historyError={sess.historyError} approvalError={sess.approvalError}
            decidingApproval={sess.decidingApproval} scheduleApprovals={sess.scheduleApprovals} handleApproval={sess.handleApproval}
            olderCursor={sess.olderCursor} loadingOlder={sess.loadingOlder} loadOlder={loadOlder} loadedTopics={loadedTopics} visibleTopicId={visibleTopicId}
            setVisibleTopicId={setVisibleTopicId} highlightedTopicId={highlightedTopicId} jumpToTopic={jumpToTopic} resumeTopic={resumeTopic}
            jumpToLatest={jumpToLatest} stick={stick} scrollSnapshotsRef={scrollSnapshotsRef} prevTabKeyRef={prevTabKeyRef} prependAnchorRef={prependAnchorRef}
            timelineTarget={timelineTarget} liveReasoning={liveReasoning} liveTools={liveTools} topicNotice={sess.topicNotice} queuedPrompts={sess.queuedPrompts}
            promoteQueuedToSteer={sess.promoteQueuedToSteer} cancelQueuedPrompt={sess.cancelQueuedPrompt} voiceEnabled={voiceEnabled} aiName={brandName}
            onOpenOffice={() => setDest("office")} onOpenApprovals={() => { setRightSidebarTab("mind"); setRightSidebarOpen(true); }} composerRef={composerRef}
            droidProps={{ baseUrl, droidSleeping: sys.droidSleeping, droidBusy: sys.droidBusy, estopBusy: sys.estopBusy, estopActive: Boolean(sys.resources.estop_active),
              droidPreview: sys.droidPreview, setDroidPreview: sys.setDroidPreview, droidCameraState: sys.droidCameraState, droidDevices: sys.droidDevices,
              droidPose: sys.droidPose, setDroidPose: sys.setDroidPose, droidVoiceEnrolled: sys.droidVoiceEnrolled, droidAutoPark: sys.droidAutoPark,
              setDroidAutoPark: sys.setDroidAutoPark, droidStatusMsg: sys.droidStatusMsg, setDroidStatusMsg: sys.setDroidStatusMsg,
              setDroidBusy: sys.setDroidBusy, wakeDroid: sys.wakeDroid, sleepDroid: sys.sleepDroid, toggleEstop: sys.toggleEstop }}
            composerProps={{ baseUrl, dest, prompt, setPrompt, pendingImages, setPendingImages, pendingFiles, setPendingFiles, composerRef,
              sending: sess.sending, historyState: sess.historyState, sendShortcut, suggested, acceptSuggestion: () => { setPrompt(suggested); composerRef.current?.focus(); },
              voiceEnabled, stopBusy: sess.stopBusy, onStop: sess.stopActiveRun, onSend: handleSend, onOpenDroid: () => setDest("droid"),
              models: ws.models, modelName, effort, pickerBusy: ws.pickerBusy, pickerError: ws.pickerError, loadPicker: ws.loadPicker, pickModelOrEffort: ws.pickModelOrEffort,
              liveReasoning, setLiveReasoning, liveTools, setLiveTools, contextUsage, estTokens, resources: sys.resources, health: sys.health,
              approvalMode: sys.approvalMode, approvalModeBusy: sys.approvalModeBusy, approvalModeError: sys.approvalModeError, selectApprovalMode: sys.selectApprovalMode, dragActive, setDragActive }} />

          <ErrorBoundary label={currentViewLabel} resetKeys={[dest]}>
            <WorkspaceDestinationView baseUrl={baseUrl} dest={dest} foundation={foundation} ws={ws} modelPanel={modelPanel} setDest={setDest}
              settingsNode={<SettingsPageHost baseUrl={baseUrl} activeSessionId={sess.activeSessionId} mode={mode} theme={theme}
                setAppearanceMode={(next) => { setMode(next); setBackground(""); setForeground(""); }} resources={sys.resources} liveCogMode={liveCogMode}
                estopBusy={sys.estopBusy} idleLifeBusy={sys.idleLifeBusy} toggleEstop={sys.toggleEstop} toggleIdleLife={sys.toggleIdleLife}
                identity={ws.identity} setIdentity={ws.setIdentity} idAiName={ws.idAiName} setIdAiName={ws.setIdAiName} idOwnerName={ws.idOwnerName}
                setIdOwnerName={ws.setIdOwnerName} idSavedMsg={ws.idSavedMsg} setIdSavedMsg={ws.setIdSavedMsg} setAwakeningOpen={setAwakeningOpen}
                avatarUploadBusy={avatarUploadBusy} avatarUploadMsg={avatarUploadMsg}
                handleAvatarUpload={async (file) => { setAvatarUploadBusy(true); setAvatarUploadMsg("Uploading..."); try { const { record, asset } = await uploadAvatar(baseUrl, file); sys.setAvatarRec(record); setAvatarUploadMsg(`Loaded ${asset.name} (${asset.format.toUpperCase()})`); } catch (err) { setAvatarUploadMsg(`Error: ${err instanceof Error ? err.message : "Avatar upload failed."}`); } finally { setAvatarUploadBusy(false); } }}
                triggerAvatarVisemeTest={async () => { const r = await fetch(`${baseUrl}/v1/avatars/jaeger/visemes?text=${encodeURIComponent("Hello! Jaeger is online and watching your studio.")}`); if (r.ok) { const d = await r.json(); setVisemes(d.frames ?? []); } }}
                modelPanel={modelPanel} setDest={setDest} />} />
          </ErrorBoundary>
        </main>

        <RightInspectorSidebar baseUrl={baseUrl} rightSidebarOpen={rightSidebarOpen} setRightSidebarOpen={setRightSidebarOpen} rightSidebarTab={rightSidebarTab}
          setRightSidebarTab={setRightSidebarTab} sending={sess.sending} runStatus={sess.runStatus} historyState={sess.historyState} workflows={ws.workflows}
          recentToolTasks={recentToolTasks} health={sys.health} activeModel={ws.activeModel} resources={sys.resources} cognition={sys.cognition} liveCogMode={liveCogMode}
          droidSleeping={sys.droidSleeping} setDest={setDest} jumpToLatest={jumpToLatest} jumpToTopic={jumpToTopic}
          onSendSideQuestion={(text) => handleSend(text)} characters={characters} characterId={characterId} activeCharacter={activeCharacter}
          characterPortrait={characterPortrait} identityLoaded={ws.identityLoaded} characterPending={characterPending} characterError={characterError}
          selectCharacter={async (cid) => { setCharacterPending(true); setCharacterError(""); try { ws.setIdentity(await switchGatewayCharacter(baseUrl, ws.identity, cid)); } catch (err) { setCharacterError(err instanceof Error ? err.message : "Could not change character."); } finally { setCharacterPending(false); } }}
          avatarRec={sys.avatarRec} avatarMode={avatarMode} avatarModelUrl={avatarModelUrl} avatarImageUrl={avatarImageUrl} truthClip={truthClip}
          liveEmotion={liveEmotion} visemes={visemes} triggerAvatarVisemeTest={async () => { const r = await fetch(`${baseUrl}/v1/avatars/jaeger/visemes?text=${encodeURIComponent("Hello! Jaeger is online and watching your studio.")}`); if (r.ok) { const d = await r.json(); setVisemes(d.frames ?? []); } }}
          setAvatarEmotion={async (emotion) => { const r = await fetch(`${baseUrl}/v1/avatars/jaeger/live`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ emotion, intensity: 0.8 }) }); if (r.ok) { const d = await r.json(); sys.setAvatarRec((p) => ({ ...p, live: d.live })); } }} />
      </div>
    </ErrorBoundary>
  );
}
