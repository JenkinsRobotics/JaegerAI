import {openChatTabs} from './openChatTabs.ts';
// The chat controller: the one place the chat module talks to the gateway client. It subscribes to events, feeds them to
// the pure reducer, and exposes the actions the screen needs (send, stop, retry, sessions, models, routing, health).
// Components read `getState()` through useSyncExternalStore and call these methods; they never call the gateway directly.
import type { ChatSearchHit, Gateway, GatewayEvent, ModelInfo, RoutingInfo, SessionExportFile, SessionExportFormat, SessionInteractiveMode, SessionLineage, SessionCompressResult, SessionContextSnapshot, SessionDiffInfo, SessionRewindResult, SessionSummary , RequestDecision } from '../gateway/index.ts';
import type { Effort } from './composer-model.ts';
import { composerDraftStore } from './composer-store.ts';
import { emptyState, isStreaming, reduce, retryImages, retryInputId, retryPrompt, type ChatAction, type ChatState } from './state.ts';

export type ChatListener = (state: ChatState) => void;
export type ChatControllerOptions = { startBlank?: boolean; initialSessionId?: string; healthIntervalMs?: number; now?: () => number };

const errorMessage = (e: unknown): string => (e instanceof Error ? e.message : typeof e === 'string' ? e : e ? String(e) : 'Unknown error');

export class ChatController {
  readonly gateway: Gateway;
  private readonly options: ChatControllerOptions;
  private state: ChatState = emptyState();
  private listeners = new Set<ChatListener>();
  private unsubscribe: (() => void) | null = null;
  private healthTimer: ReturnType<typeof setInterval> | null = null;
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private flushRaf: number | null = null;
  private pendingNotify = false;
  private sessionSeq = 0; // only the latest openSession result may become the transcript
  private historySeq = 0;
  // Only passive display state crosses tab switches. Prompts and routing come from the gateway.
  private previews = new Map<string, Pick<ChatState, 'rows'|'pending'|'turnState'|'todoSteps'|'todoRequestId'> & {unread: boolean}>();
  private unsubscribeBackground?: () => void;

  tabStatus(sid: string) {
    const view = this.previews.get(sid);
    if (!view || sid === this.state.sessionId) return '';
    return view.pending || view.turnState === 'running' || view.turnState === 'recovering' ? 'Running' : view.unread ? 'Unread' : '';
  }

  private backgroundEvent(sid: string, event: GatewayEvent) {
    const view = this.previews.get(sid);
    if (!view || sid === this.state.sessionId) return;
    const before = this.tabStatus(sid);
    const next = reduce({...emptyState(), ...view, sessionId: sid}, {...event, sessionId: sid} as ChatAction);
    const {pending, turnState, todoSteps, todoRequestId} = next;
    this.previews.set(sid, {rows: next.rows.slice(-100), pending, turnState, todoSteps, todoRequestId,
      unread: event.type !== 'history' && (view.unread || event.type === 'message.complete' || event.type === 'error')});
    if (before !== this.tabStatus(sid)) {
      this.state = {...this.state};
      this.pendingNotify = true;
      this.flushListeners();
    }
  }
  private localSeq = 0;
  private pendingClearSessions = new Set<string>();
  private started = false;
  private startPromise: Promise<void> | null = null;
  private userNavigated = false;
  private creatingSession: Promise<SessionSummary | null> | null = null;

  constructor(gateway: Gateway, options: ChatControllerOptions = {}) {
    this.gateway = gateway;
    this.options = options;
    this.state = { ...this.state, sessionId: options.initialSessionId ?? null };
  }

  /** Explicit shared-default action, separate from the chat-bar picker. */
  async setGlobalDefault(modelId: string): Promise<RoutingInfo> {
    return this.gateway.setRouting({primary:modelId});
  }

  getState = (): ChatState => this.state;

  subscribe = (listener: ChatListener): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private flushListeners(): void {
    if (this.flushRaf !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.flushRaf);
      this.flushRaf = null;
    }
    if (this.flushTimer !== null) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    if (!this.pendingNotify) return;
    this.pendingNotify = false;
    const current = this.state;
    for (const listener of this.listeners) listener(current);
  }

  /**
   * Authoritative event ingestion ALWAYS runs synchronously inside reduce() so background-tab
   * throttling can never lose, reorder, or duplicate events. Presentation notification batches
   * rapid streaming deltas while flushing immediately for lifecycle/finalization events.
   */
  private dispatch(action: ChatAction): void {
    if (action.type === 'session.removed') this.previews.delete(action.sessionId);
    if (action.type === 'history' && action.sessionId) this.previews.delete(action.sessionId);
    const resume = action.type === 'session.selected' && action.loading ?
      (action.sessionId === this.state.sessionId ? this.state : this.previews.get(action.sessionId)) : undefined;
    if (action.type === 'session.selected') {
      const { sessionId, rows, sessions } = this.state;
      if (sessionId && (rows.length || isStreaming(this.state) || this.state.todoSteps.length) && sessions.some(s => s.sessionId === sessionId)) {
        this.previews.delete(sessionId);
        const {pending, turnState, todoSteps, todoRequestId} = this.state;
        this.previews.set(sessionId, {rows: rows.slice(-100), pending, turnState, todoSteps, todoRequestId, unread: false});
        if (this.previews.size > 5) this.previews.delete(this.previews.keys().next().value!);
      }
    }
    const next = reduce(this.state, action);
    if (next === this.state) return;
    if (action.type === 'session.selected') this.previews.delete(action.sessionId);
    this.state = resume ? {...next, pending: resume.pending, turnState: resume.turnState,
      todoSteps: resume.todoSteps, todoRequestId: resume.todoRequestId} : next;
    const isDelta = action.type === 'message.delta';
    if (!isDelta || typeof window === 'undefined') {
      this.pendingNotify = true;
      this.flushListeners();
      return;
    }
    this.pendingNotify = true;
    if (this.flushRaf !== null || this.flushTimer !== null) return;
    const hidden = typeof document !== 'undefined' && document.hidden;
    if (!hidden && typeof requestAnimationFrame === 'function') {
      this.flushRaf = requestAnimationFrame(() => {
        this.flushRaf = null;
        this.flushListeners();
      });
    } else {
      this.flushTimer = setTimeout(() => {
        this.flushTimer = null;
        this.flushListeners();
      }, 16);
    }
  }

  /** Connect, load sessions, models and routing, and open the selected (or most recent) session. Safe to call twice. */
  start(): Promise<void> {
    if (this.startPromise) return this.startPromise;
    this.startPromise = this.open().catch(() => undefined);
    return this.startPromise;
  }

  private async open(): Promise<void> {
    this.started = true;
    this.unsubscribeBackground = this.gateway.onBackgroundEvent?.((sid, event) => this.backgroundEvent(sid, event));
    this.unsubscribe = this.gateway.onEvent((event) => this.onGatewayEvent(event));
    this.dispatch({ type: 'connection', state: 'connecting' });
    this.gateway.connect().then(
      () => this.dispatch({ type: 'connection', state: 'open' }),
      () => this.dispatch({ type: 'connection', state: 'closed' }),
    );
    // Do not block initial chat selection on slow model-provider enumeration.
    const bgHealth = this.refreshHealth();
    const bgModels = this.refreshModels();
    const bgRouting = this.refreshRouting();
    await this.refreshSessions();
    const interval = this.options.healthIntervalMs ?? 15_000;
    if (!this.started) return;
    if (interval > 0) this.healthTimer = setInterval(() => {
      void this.refreshHealth();
      this.syncVisibleSessions();
    }, interval);
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', this.syncVisibleSessions);
    if (typeof window !== 'undefined') window.addEventListener('focus', this.syncVisibleSessions);

    if (this.options.startBlank && !this.state.sessionId) {
      void Promise.allSettled([bgHealth, bgModels, bgRouting]);
      return;
    }
    if (this.userNavigated || this.state.sessionId) {
      const current = this.state.sessionId;
      if (current) await this.selectSession(current);
      void Promise.allSettled([bgHealth, bgModels, bgRouting]);
      return;
    }
    let startView: 'new' | 'last' | null = null;
    try {
      const sessCfg = await (this.gateway as unknown as { getSettingsSection?: (id: string) => Promise<Record<string, unknown>> }).getSettingsSection?.('sessions');
      if (sessCfg?.start_view === 'new' || sessCfg?.start_view === 'last') startView = sessCfg.start_view;
    } catch {
      // ignore if settings API unavailable
    }
    if (this.userNavigated || this.state.sessionId) {
      void Promise.allSettled([bgHealth, bgModels, bgRouting]);
      return;
    }
    if (startView === 'new') {
      // Respect user preference: stay on a clean, working blank New Chat ready to send immediately.
      void Promise.allSettled([bgHealth, bgModels, bgRouting]);
      return;
    }
    if (startView === 'last' && typeof window !== 'undefined') {
      try {
        const lastId = window.localStorage.getItem('jaeger.nexus.lastSessionId') || '';
        const match = lastId ? this.state.sessions.find((s) => s.sessionId === lastId && !s.archived) : undefined;
        if (match) {
          await this.selectSession(match.sessionId);
          void Promise.allSettled([bgHealth, bgModels, bgRouting]);
          return;
        }
      } catch {
        // ignore storage errors
      }
    }
    // Deterministic fallback: primary Jaeger/Ares dispatch home -> primary non-agent chat -> fresh chat.
    // Never silently jump into an unrelated specialist agent's thread.
    const primary = this.state.sessions.find((s) => s.isDispatch && !s.archived)
      ?? [...this.state.sessions]
        .filter((s) => !s.archived && !s.isGroup && (!s.agentId || s.agentId === 'jaeger' || s.agentId === 'default'))
        .sort((a, b) => b.updatedAt - a.updatedAt)[0];
    if (primary) {
      await this.selectSession(primary.sessionId);
    } else if (this.state.sessionsLoaded) {
      await this.newSession(undefined, true);
    }
    void Promise.allSettled([bgHealth, bgModels, bgRouting]);
  }

  /** Gateway events carry the session when the client knows it; otherwise they belong to the open session. */
  private onGatewayEvent(event: GatewayEvent): void {
    if (event.type === 'settings.updated') {
      if (typeof window !== 'undefined') window.dispatchEvent(new Event('nexus-settings-updated'));
      void this.refreshRouting();
      if (
        event.changedKeys.some(
          (k) =>
            k === 'model' ||
            k === 'session_model' ||
            k === 'primary' ||
            k === 'fallback' ||
            k === 'reasoning_effort' ||
            k.startsWith('providers.') ||
            k.startsWith('models.'),
        )
      ) {
        void this.refreshModels(false);
      }
      return;
    }
    const tagged = event as GatewayEvent & { sessionId?: string };
    const eventSid = tagged.sessionId ?? this.state.sessionId ?? undefined;
    if (tagged.sessionId && tagged.sessionId !== this.state.sessionId && !this.pendingClearSessions.has(tagged.sessionId)) {
      this.backgroundEvent(tagged.sessionId, event);
      return;
    }
    if (eventSid && this.pendingClearSessions.has(eventSid)) {
      if (event.type === 'message.delta' || event.type === 'turn.state') return;
      if (event.type === 'message.complete') {
        this.pendingClearSessions.delete(eventSid);
        this.historySeq++;
        this.dispatch({ type: 'history', messages: [], sessionId: eventSid });
        return;
      }
      // translateEvent maps message.complete (cleared: true) and session.cleared to history.
      if (event.type === 'history') {
        this.pendingClearSessions.delete(eventSid);
      }
    }
    if (event.type === 'history' && eventSid === this.state.sessionId) this.historySeq++;
    const wasDisconnected = event.type === 'connection' && event.state === 'open' && this.state.connection !== 'open';
    this.dispatch({ ...tagged, sessionId: eventSid } as ChatAction);
    if (wasDisconnected || event.type === 'message.complete') {
      this.syncVisibleSessions();
      if (event.type === 'message.complete' && this.state.sessionId) {
        const activeSess = this.state.sessions.find((s) => s.sessionId === this.state.sessionId);
        if (activeSess?.isGroup) {
          void this.openSession(this.state.sessionId);
        }
      }
    }
  }

  async dispose(): Promise<void> {
    this.started = false;
    this.unsubscribeBackground?.();
    this.previews.clear();
    this.sessionSeq++;
    this.sessionListSeq++;
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', this.syncVisibleSessions);
    if (typeof window !== 'undefined') window.removeEventListener('focus', this.syncVisibleSessions);
    this.unsubscribe?.();
    this.unsubscribe = null;
    if (this.healthTimer) clearInterval(this.healthTimer);
    this.healthTimer = null;
    if (this.flushRaf !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.flushRaf);
      this.flushRaf = null;
    }
    if (this.flushTimer !== null) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    this.pendingNotify = false;
    this.sessionSeq++;
  }

  /** Ask the gateway to reconnect; the connection event that follows updates the banner. */
  async reconnect(): Promise<void> {
    this.dispatch({ type: 'connection', state: 'connecting' });
    try {
      await this.gateway.connect();
      this.dispatch({ type: 'connection', state: 'open' });
      await this.refreshHealth();
    } catch (e) {
      this.dispatch({ type: 'connection', state: 'closed' });
      this.dispatch({ type: 'error', message: `Could not reconnect: ${errorMessage(e)}` });
    }
  }

  async refreshHealth(): Promise<void> {
    try {
      const health = await this.gateway.health();
      this.dispatch({ type: 'health.checked', health });
    } catch {
      this.dispatch({ type: 'health.checked', health: null });
    }
  }

  private sessionListSeq = 0;
  private syncingSessions = false;
  private syncVisibleSessions = () => {
    if (!this.started || this.syncingSessions || (typeof document !== 'undefined' && document.hidden)) return;
    this.syncingSessions = true;
    void this.refreshSessions().finally(() => { this.syncingSessions = false; });
  };

  async refreshSessions(): Promise<void> {
    const seq = ++this.sessionListSeq;
    try {
      const sessions = await this.gateway.listSessions();
      if (seq !== this.sessionListSeq) return;
      this.dispatch({ type: 'sessions.loaded', sessions });
    } catch {
      // the list keeps its last value; the offline banner covers an unreachable gateway
    }
  }

  async listArchivedSessions(): Promise<SessionSummary[]> {
    try {
      return await this.gateway.listSessions({ archived: 'only' });
    } catch {
      return [];
    }
  }

  async refreshModels(strict=false): Promise<void> {
    try {
      this.dispatch({ type: 'models.loaded', models: await this.gateway.listModels(strict) });
    } catch {
      if(strict)throw new Error('Could not refresh models.');
      // the picker shows the routing's model until the list loads
    }
  }

  async followDefault():Promise<boolean>{
    const sid=this.state.sessionId;
    const routing=await this.gateway.composer?.followDefault?.(sid);
    if(!routing||this.state.sessionId!==sid)return false;
    this.dispatch({type:'routing.set',routing});
    return true;
  }

  async refreshRouting(sessionId?: string | null): Promise<void> {
    const sid = sessionId !== undefined ? sessionId : this.state.sessionId;
    try {
      const routing = await this.gateway.getRouting(sid);
      if (this.state.sessionId !== sid) return;
      this.dispatch({ type: 'routing.set', routing });
    } catch {
      // keep the last known routing
    }
  }

  /** Change only this conversation's model; never silently change the shared default. */
  async setPrimary(modelId: string): Promise<RoutingInfo | null> {
    try {
      const sid=this.state.sessionId;
      const provider=this.state.models.find(m=>m.id===modelId)?.provider??'Custom';
      let routing:RoutingInfo;
      if(modelId==='auto'){
        if(!this.gateway.composer?.followDefault)throw Error('Chat default selection unavailable');
        routing=await this.gateway.composer.followDefault(sid);
      }else{
        if(!this.gateway.composer?.selectModel)throw Error('Chat selection unavailable');
        routing=await this.gateway.composer.selectModel(sid,provider,modelId);
      }
      if(sid!==this.state.sessionId)return null;
      this.dispatch({ type: 'routing.set', routing });
      return routing;
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not switch model: ${errorMessage(e)}` });
      return null;
    }
  }

  async openSession(sessionId: string): Promise<void> {
    if (this.state.sessionId !== sessionId) return;
    const seq = ++this.sessionSeq;
    const histBefore = this.historySeq;
    try {
      const messages = await this.gateway.openSession(sessionId);
      if (seq !== this.sessionSeq || this.state.sessionId !== sessionId) return; // a slower reply for a session we left
      if (this.historySeq === histBefore) {
        this.dispatch({ type: 'history', messages, sessionId });
      }
    } catch (e) {
      if (seq !== this.sessionSeq) return;
      this.dispatch({ type: 'error', message: `Could not open the conversation: ${errorMessage(e)}`, sessionId });
    }
  }

  /** Switch to a session: paint recent rows immediately while resubscribing to live history. */
  async selectSession(sessionId: string): Promise<void> {
    if (!sessionId) return;
    this.userNavigated = true;
    if (!this.state.sessionId) composerDraftStore.adopt(sessionId);
    try {
      if (typeof window !== 'undefined') window.localStorage.setItem('jaeger.nexus.lastSessionId', sessionId);
    } catch {
      // ignore storage errors
    }
    const preview = this.state.sessionId === sessionId ? this.state.rows : this.previews.get(sessionId)?.rows;
    this.dispatch({ type: 'session.selected', sessionId, preview, loading: true });
    void this.refreshSessionMode(sessionId);
    void this.refreshRouting(sessionId);
    await this.openSession(sessionId);
  }

  async refreshSessionMode(sessionId?: string): Promise<void> {
    const sid = sessionId ?? this.state.sessionId;
    if (!sid || !this.gateway.getSessionMode) return;
    try {
      const info = await this.gateway.getSessionMode(sid);
      this.dispatch({ type: 'session.mode.loaded', sessionId: sid, mode: info.mode });
    } catch {
      // keep current mode if endpoint is unreachable
    }
  }

  async setSessionMode(mode: SessionInteractiveMode | 'default'): Promise<boolean> {
    const sid = this.state.sessionId;
    if (!sid || !this.gateway.setSessionMode) return false;
    try {
      const info = await this.gateway.setSessionMode(sid, mode);
      this.dispatch({ type: 'session.mode.loaded', sessionId: sid, mode: info.mode });
      return true;
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not change session mode: ${errorMessage(e)}` });
      return false;
    }
  }

  async newSession(title?: string, adoptEarly = false): Promise<SessionSummary | null> {
    if (this.creatingSession) return this.creatingSession;
    this.userNavigated = true;
    const job = (async () => {
      try {
        const session = await this.gateway.createSession(title);
        this.sessionSeq++;
        if (adoptEarly) composerDraftStore.adopt(session.sessionId);
        try {
          if (typeof window !== 'undefined') window.localStorage.setItem('jaeger.nexus.lastSessionId', session.sessionId);
        } catch {
          // ignore storage errors
        }
        this.dispatch({ type: 'session.added', session });
        this.dispatch({ type: 'session.selected', sessionId: session.sessionId });
        this.dispatch({ type: 'history', messages: [], sessionId: session.sessionId });
        void this.refreshSessionMode(session.sessionId);
        void this.refreshRouting(session.sessionId);
        void this.openSession(session.sessionId);
        await this.refreshSessions();
        return session;
      } catch (e) {
        this.dispatch({ type: 'error', message: `Could not start a new chat: ${errorMessage(e)}` });
        return null;
      } finally {
        this.creatingSession = null;
      }
    })();
    this.creatingSession = job;
    return job;
  }

  async startDirectSession(agentId:string,title:string) {
    const nav=this.gateway.navigation;
    if (!nav) throw Error('Chat unavailable');
    this.userNavigated = true;
    const session=await nav.chat(agentId,title);
    if (session.isHome || session.isGroup || session.isDispatcher || session.isDispatch) throw Error('Expected separate session');
    this.dispatch({type:'session.added',session});
    await this.selectSession(session.sessionId);
  }

  async startWithAgent(agentIds:string[],title?:string,locks?:Record<string,string>,mode?:string){
    const nav=this.gateway.navigation;
    if(!nav)throw Error('Chat unavailable');
    this.userNavigated = true;
    const session=title?await nav.createGroup(title,agentIds,locks,mode):await nav.chat(agentIds[0]);
    this.dispatch({type:'session.added',session});
    await this.selectSession(session.sessionId);
  }

  async loadGroupSettings(groupId: string): Promise<void> {
    if (!groupId || !this.gateway.groups) return;
    const targetSid = this.state.sessionId;
    try {
      const res = await this.gateway.groups.getSettings(groupId);
      if (this.state.sessionId === targetSid) {
        this.dispatch({ type: 'group.settings.loaded', sessionId: targetSid ?? undefined, settings: res.settings });
      }
    } catch {
      // Group settings endpoint optional on legacy mock gateways
    }
  }

  async patchGroupSettings(groupId: string, patch: Record<string, unknown>): Promise<void> {
    if (!groupId || !this.gateway.groups) return;
    const targetSid = this.state.sessionId;
    const res = await this.gateway.groups.updateSettings(groupId, patch);
    if (this.state.sessionId === targetSid) {
      this.dispatch({ type: 'group.settings.loaded', sessionId: targetSid ?? undefined, settings: res.settings });
    }
  }

  async openPersistentAgentSession(agentId: string, targetSessionId?: string): Promise<void> {
    const explicitTarget = targetSessionId?.trim();
    if (explicitTarget) {
      await this.selectSession(explicitTarget);
      await this.refreshSessions();
      return;
    }
    const normalized = agentId.trim().toLowerCase() || 'jaeger';
    const isPrimary = normalized === 'jaeger' || normalized === 'default';
    const nav = this.gateway.navigation;
    if (nav?.openPersistent) {
      try {
        const session = await nav.openPersistent(agentId);
        if (!this.state.sessions.some((s) => s.sessionId === session.sessionId)) {
          this.dispatch({ type: 'session.added', session });
        }
        await this.selectSession(session.sessionId);
        return;
      } catch (e) {
        this.dispatch({ type: 'error', message: `Could not open persistent chat: ${errorMessage(e)}` });
        return;
      }
    }
    const canonicalPrefix = `sess_bot_${normalized}`;
    const existing = isPrimary
      ? this.state.sessions.find((s) => !s.archived && (s.isDispatcher || s.isDispatch || s.isHome || s.sessionId === 'sess_jaeger_chat'))
      : this.state.sessions.find(
          (s) =>
            !s.archived &&
            (s.sessionId === canonicalPrefix ||
              (s.sessionId.startsWith(`${canonicalPrefix}_`) && /^\d+$/.test(s.sessionId.slice(canonicalPrefix.length + 1)))),
        ) ??
        this.state.sessions.find(
          (s) =>
            !s.archived &&
            (s.sessionId === `sess_phone_home_${normalized}` || (s.isHome && (s.agentId || '').trim().toLowerCase() === normalized)),
        );
    if (existing) {
      await this.selectSession(existing.canonicalSessionId || existing.sessionId);
      return;
    }
    if (isPrimary) {
      await this.newSession();
    } else if (nav) {
      await this.startWithAgent([agentId]);
    }
  }
  async pinChat(sessionId:string,pinned:boolean){
    if(!this.gateway.pinChat)return false;
    try{
      await this.gateway.pinChat(sessionId,pinned);
      this.dispatch({type:'session.patch',sessionId,patch:{pinned}});
      return true;
    }catch{return false;}
  }

  async renameSession(sessionId: string, title: string): Promise<void> {
    const clean = title.trim();
    if (!clean) return;
    try {
      await this.gateway.renameSession(sessionId, clean);
      this.dispatch({ type: 'session.patch', sessionId, patch: { title: clean } });
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not rename: ${errorMessage(e)}` });
    }
  }

  /** Branch a chat into a new one (lineage-named by the Gateway) and open it. One key per click, so a retried request can't make a duplicate. */
  async branchSession(sessionId: string): Promise<SessionSummary | null> {
    if (!this.gateway.branchSession) { this.dispatch({ type: 'error', message: 'Branching is unavailable on this gateway.' }); return null; }
    const idempotencyKey = globalThis.crypto?.randomUUID?.() ?? `branch-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    try {
      const session = await this.gateway.branchSession(sessionId, { idempotencyKey });
      this.dispatch({ type: 'session.added', session });
      await this.selectSession(session.sessionId);
      await this.refreshSessions();
      return session;
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not branch: ${errorMessage(e)}` });
      return null;
    }
  }

  /** Fetch a redacted transcript for download; null when the gateway can't export. */
  async exportSession(sessionId: string, format: SessionExportFormat = 'md'): Promise<SessionExportFile | null> {
    if (!this.gateway.exportSession) return null;
    try {
      return await this.gateway.exportSession(sessionId, format);
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not export: ${errorMessage(e)}` });
      return null;
    }
  }

  /** Search every chat's messages. null means search is unavailable or failed; the caller says so in place (no chat error row). */
  async searchChats(query: string, limit = 20): Promise<ChatSearchHit[] | null> {
    if (!this.gateway.searchChats) return null;
    if (query.trim().length < 2) return [];
    try {
      return await this.gateway.searchChats(query.trim(), { limit });
    } catch {
      return null;
    }
  }

  /** A chat's parents and branches for the branches view; null when the gateway can't tell. */
  async sessionLineage(sessionId: string): Promise<SessionLineage | null> {
    if (!this.gateway.sessionLineage) return null;
    try {
      return await this.gateway.sessionLineage(sessionId);
    } catch {
      return null;
    }
  }

  /** Fetch workspace diff and shadow checkpoints for a session; null when unsupported or failed. */
  async getSessionDiff(sessionId: string, checkpointId?: string): Promise<SessionDiffInfo | null> {
    if (!this.gateway.getSessionDiff) return null;
    try {
      return await this.gateway.getSessionDiff(sessionId, checkpointId);
    } catch {
      return null;
    }
  }

  /** Rewind a session to a workspace checkpoint and/or trim messages after a message ID, then reload history. */
  async rewindSession(
    sessionId: string,
    opts: { checkpointId?: string; messageId?: number },
  ): Promise<SessionRewindResult | null> {
    if (!this.gateway.rewindSession) return null;
    const res = await this.gateway.rewindSession(sessionId, opts);
    if (res.ok) {
      if (this.state.sessionId === sessionId) await this.selectSession(sessionId);
      await this.refreshSessions();
    }
    return res;
  }

  /** Manually compact a session's conversation context on the gateway, then reload history. */
  async compressSession(sessionId: string): Promise<SessionCompressResult | null> {
    if (!this.gateway.compressSession) return null;
    const res = await this.gateway.compressSession(sessionId);
    if (res.ok && res.compacted) {
      if (this.state.sessionId === sessionId) await this.selectSession(sessionId);
      await this.refreshSessions();
    }
    return res;
  }

  async getSessionContext(sessionId: string): Promise<SessionContextSnapshot | null> {
    if (!this.gateway.getSessionContext) return null;
    return await this.gateway.getSessionContext(sessionId);
  }

  async updateSessionContext(
    sessionId: string,
    patch: { disabledIds?: string[]; attachedFiles?: string[] },
  ): Promise<SessionContextSnapshot | null> {
    if (!this.gateway.updateSessionContext) return null;
    return await this.gateway.updateSessionContext(sessionId, patch);
  }

  /** The canonical persistent Jaeger chat, never a side conversation. */
  private primaryPersistentSessionId(): string | null {
    const home = this.state.sessions.find((session) => !session.archived && (session.isDispatcher || session.isDispatch || session.isHome || session.sessionId === 'sess_jaeger_chat'));
    return home?.sessionId ?? null;
  }

  /** Re-read agent directory and persona after the primary chat is replaced. Failures do not create a chat. */
  private async refreshIdentities(): Promise<void> {
    const tasks: Promise<unknown>[] = [];
    if (this.gateway.getIdentity) tasks.push(this.gateway.getIdentity().catch(() => undefined));
    const listAgents = this.gateway.navigation?.agents;
    if (listAgents) tasks.push(listAgents().catch(() => undefined));
    await Promise.all(tasks);
    if (typeof window !== 'undefined') window.dispatchEvent(new Event('nexus-identities-refresh'));
  }

  /**
   * Archive the primary persistent chat and select the replacement the gateway returns.
   * A failure leaves the current chat selected and does not create another one.
   */
  async archivePrimaryHome(sessionId?: string): Promise<SessionSummary | null> {
    const id = (sessionId ?? this.primaryPersistentSessionId() ?? '').trim();
    if (!id || !this.gateway.archiveHomeSession) {
      this.dispatch({ type: 'error', message: 'Could not archive this chat. No new chat was created.' });
      return null;
    }
    let replacement: SessionSummary;
    try {
      replacement = await this.gateway.archiveHomeSession(id);
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not archive this chat: ${errorMessage(e)}` });
      return null;
    }
    if (!replacement?.sessionId || replacement.sessionId === id) {
      this.dispatch({ type: 'error', message: 'Could not archive this chat. No new chat was created.' });
      return null;
    }
    this.dispatch({
      type: 'session.patch',
      sessionId: id,
      patch: { archived: true, isHome: false, isDispatcher: false, isDispatch: false },
    });
    const fresh: SessionSummary = {
      ...replacement,
      archived: false,
      isHome: replacement.isHome ?? true,
      isDispatcher: replacement.isDispatcher ?? true,
    };
    if (this.state.sessions.some((session) => session.sessionId === fresh.sessionId)) {
      this.dispatch({ type: 'session.patch', sessionId: fresh.sessionId, patch: fresh });
    } else {
      this.dispatch({ type: 'session.added', session: fresh });
    }
    await this.selectSession(fresh.sessionId);
    await this.refreshSessions();
    await this.refreshIdentities();
    return fresh;
  }

  /** Delete a conversation. If it was the open one, the most recent remaining conversation opens, or a new one starts. */
  async deleteSession(sessionId: string): Promise<void> {
    const wasOpen = this.state.sessionId === sessionId;
    try {
      await this.gateway.deleteSession(sessionId);
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not delete: ${errorMessage(e)}` });
      return;
    }
    openChatTabs.close(sessionId);
    this.dispatch({ type: 'session.removed', sessionId });
    if (!wasOpen) return;
    const latest = this.state.sessions.find(s => s.isDispatch && !s.archived)
      ?? [...this.state.sessions].sort((a, b) => b.updatedAt - a.updatedAt)[0];
    if (latest) await this.selectSession(latest.sessionId);
    else { this.dispatch({ type: 'session.selected', sessionId: '' }); await this.newSession(); }
  }

  private async ensureSession(): Promise<string | null> {
    if (this.state.sessionId) return this.state.sessionId;
    const session = await this.newSession();
    return session?.sessionId ?? null;
  }

  /** Send a message. The user's row appears at once; if the gateway never takes it, the row becomes a retryable failure. */
  async send(text: string, images?: string[], clientInputId?: string): Promise<boolean> {
    const prompt = text.trim();
    if (!prompt) return false;
    // Allow sending immediately when on a working blank New Chat (startBlank or after startup loaded).
    if (!this.state.sessionId && !this.options.startBlank && !this.state.sessionsLoaded) return false;
    const sessionId = await this.ensureSession();
    if (!sessionId) return false;
    const id = `local-${++this.localSeq}`;
    const inputId = clientInputId?.trim() || (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function' ? `in_${crypto.randomUUID()}` : `in_${Date.now()}_${this.localSeq}`);
    if (prompt.toLowerCase() === '/clear') {
      this.pendingClearSessions.add(sessionId);
      this.historySeq++;
      this.dispatch({ type: 'history', messages: [], sessionId });
      try {
        await this.gateway.send(sessionId, prompt, undefined, inputId);
      } catch {
        this.pendingClearSessions.delete(sessionId);
      }
      return true;
    }
    // A later normal turn must not inherit a pending /clear if its clear event was missed or arrived out of order.
    this.pendingClearSessions.delete(sessionId);
    this.dispatch({ type: 'sent', sessionId, id, text: prompt, images: images?.length ? images : undefined, inputId });
    try {
      await this.gateway.send(sessionId, prompt, images?.length ? images : undefined, inputId);
      return true;
    } catch (e) {
      this.dispatch({ type: 'send.failed', sessionId, id, message: errorMessage(e) || 'The message did not reach the gateway.' });
      return false;
    }
  }

  /** Resend a failed row's prompt without adding another user row, reusing inputId on unacknowledged send retries. */
  async retry(rowId: string): Promise<boolean> {
    const prompt = retryPrompt(this.state, rowId);
    if (!prompt) return false;
    return this.resend(prompt, retryImages(this.state, rowId), retryInputId(this.state, rowId));
  }

  private async resend(prompt: string, images?: string[], inputId?: string): Promise<boolean> {
    const sessionId = await this.ensureSession();
    if (!sessionId) return false;
    try {
      await this.gateway.send(sessionId, prompt, images?.length ? images : undefined, inputId);
      return true;
    } catch (e) {
      this.dispatch({ type: 'resend.failed', sessionId, message: errorMessage(e) || 'The message did not reach the gateway.', prompt, ...(images?.length ? { images } : {}), ...(inputId ? { inputId } : {}) });
      return false;
    }
  }

  /** Stop the reply in progress. The draft is closed at once; a late final message still lands in its row. */
  async stop(): Promise<void> {
    const sessionId = this.state.sessionId;
    if (!sessionId || !isStreaming(this.state)) return;
    try {
      await this.gateway.stop(sessionId);
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not stop: ${errorMessage(e)}` });
    }
    this.dispatch({ type: 'stopped', sessionId });
  }

  /** Answer an approval or question the agent raised. */
  async respond(requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]): Promise<void> {
    try {
      await this.gateway.respond(requestId, decision, value, selectedIds);
      this.dispatch({ type: 'request.answered', requestId });
    } catch (e) {
      this.dispatch({ type: 'error', message: `Could not send the decision: ${errorMessage(e)}` });
    }
  }

  /** The models for the picker, loading them once on demand. */
  async models(): Promise<ModelInfo[]> {
    if (!this.state.models.length) await this.refreshModels();
    return this.state.models;
  }
  /** Change the thinking effort through the gateway and report whether it saved. */
  async setEffort(effort: Effort): Promise<boolean> {
    try {
      const routing = await this.gateway.setRouting({ reasoning_effort: effort });
      // Count it as saved only when the gateway echoes the chosen value back.
      const saved = (routing as { reasoning_effort?: unknown } | null)?.reasoning_effort === effort;
      if (saved) this.dispatch({ type: 'routing.set', routing });
      return saved;
    } catch {
      return false;
    }
  }

}
