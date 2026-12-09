/**
 * Multi-tab normalized external store (`Thread -> Turn -> Item`) built over SessionStore.
 * Isolates per-tab drafts, scroll state, active background streams, and single resumable
 * SSE connection management outside React component state (`useSyncExternalStore`).
 */

import type { ChatMessage, MessagePart, RunStatus, SessionStreamState } from "@jaeger/ui-protocol";
import { SessionStore, type VoidListener } from "./store";
import { HttpSseTransport, type GatewayTransport, type TransportError } from "./transport";

export interface DraftImageRef { name: string; url: string; mimeType?: string }
export interface TabDraftState { text: string; images: readonly DraftImageRef[]; editing: boolean }
export interface TabScrollState { scrollTop: number; isPinnedToBottom: boolean }
export interface ThreadTabEntry { tabId: string; sessionId: string }
export interface ConnectSessionOptions { force?: boolean }
export interface SwitchTabOptions { sessionId?: string; connect?: boolean }
export interface DisconnectUnusedOptions { includeInFlight?: boolean }

export interface ThreadTurn {
  id: string;
  requestId?: string;
  userMessage: ChatMessage | null;
  assistantMessage: ChatMessage | null;
  items: readonly MessagePart[];
  status: "pending" | "streaming" | "completed";
}

export interface ActiveTabsSnapshot {
  activeTabId: string;
  openTabIds: readonly string[];
  tabSessionMap: Readonly<Record<string, string>>;
  activeBackgroundStreams: Readonly<Record<string, boolean>>;
}

export interface ThreadStoreSnapshot extends ActiveTabsSnapshot {
  sessionsById: Readonly<Record<string, SessionStore>>;
  draftByTabId: Readonly<Record<string, TabDraftState>>;
  scrollStateByTabId: Readonly<Record<string, TabScrollState>>;
  backgroundBusyCount: number;
}

export interface ThreadStoreOptions {
  transport?: GatewayTransport;
  initialActiveTabId?: string;
  initialTabs?: Array<string | ThreadTabEntry>;
  autoConnect?: boolean;
  maxIdleConnections?: number;
  keepInFlightBackgroundStreams?: boolean;
  onConnected?: (sessionId: string) => void;
  onReconnecting?: (sessionId: string, attempt: number, delayMs: number, error?: unknown) => void;
  onCursorExpired?: (sessionId: string, error: TransportError) => void;
}

const EMPTY_IMAGES: readonly DraftImageRef[] = Object.freeze([]);
const EMPTY_DRAFT: TabDraftState = Object.freeze({ text: "", images: EMPTY_IMAGES, editing: false });
const DEFAULT_SCROLL: TabScrollState = Object.freeze({ scrollTop: 0, isPinnedToBottom: true });

function isInFlightStatus(status: RunStatus): boolean {
  return status === "running" || status === "queued" || status === "awaiting_approval";
}

function boolRecordsEqual(a: Record<string, boolean>, b: Record<string, boolean>): boolean {
  const keysA = Object.keys(a);
  if (keysA.length !== Object.keys(b).length) return false;
  return keysA.every((k) => a[k] === b[k]);
}

function imagesEqual(a: readonly DraftImageRef[], b: readonly DraftImageRef[]): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  return a.every((x, i) => {
    const y = b[i]!;
    return x.name === y.name && x.url === y.url && x.mimeType === y.mimeType;
  });
}

function subscribeSet(set: Set<VoidListener>, listener: VoidListener): () => void {
  set.add(listener);
  return () => { set.delete(listener); };
}

function subscribeBucket(map: Map<string, Set<VoidListener>>, key: string, listener: VoidListener): () => void {
  let bucket = map.get(key);
  if (!bucket) { bucket = new Set(); map.set(key, bucket); }
  bucket.add(listener);
  return () => {
    const cur = map.get(key);
    if (!cur) return;
    cur.delete(listener);
    if (cur.size === 0) map.delete(key);
  };
}

function emitSet(set: Set<VoidListener>): void { for (const fn of [...set]) fn(); }
function emitBucket(map: Map<string, Set<VoidListener>>, key: string): void {
  const bucket = map.get(key);
  if (bucket) emitSet(bucket);
}
function omitKey<T>(rec: Record<string, T>, key: string): Record<string, T> {
  const next = { ...rec };
  delete next[key];
  return next;
}
interface ManagedConnection { sessionId: string; disconnect: () => void; connectedAt: number }

export class ThreadStore {
  private readonly transport: GatewayTransport;
  private readonly maxIdleConnections: number;
  private readonly keepInFlightBackgroundStreams: boolean;
  private readonly autoConnect: boolean;
  private readonly onConnected?: (sessionId: string) => void;
  private readonly onReconnecting?: (sessionId: string, attempt: number, delayMs: number, error?: unknown) => void;
  private readonly onCursorExpired?: (sessionId: string, error: TransportError) => void;

  private activeTabId = "";
  private openTabIds: string[] = [];
  private tabSessionMap: Record<string, string> = {};
  private sessionsById: Record<string, SessionStore> = {};
  private sessionMetaUnsubs = new Map<string, () => void>();
  private draftByTabId: Record<string, TabDraftState> = {};
  private scrollStateByTabId: Record<string, TabScrollState> = {};
  private activeBackgroundStreams: Record<string, boolean> = {};
  private backgroundBusyCount = 0;

  private readonly connections = new Map<string, ManagedConnection>();
  private connectionManagerEngaged = false;
  private connectionClock = 0;

  private readonly globalListeners = new Set<VoidListener>();
  private readonly activeTabsListeners = new Set<VoidListener>();
  private readonly backgroundBusyListeners = new Set<VoidListener>();
  private readonly draftListeners = new Map<string, Set<VoidListener>>();
  private readonly scrollListeners = new Map<string, Set<VoidListener>>();

  private cachedGlobalSnapshot: ThreadStoreSnapshot | null = null;
  private cachedActiveTabsSnapshot: ActiveTabsSnapshot | null = null;

  constructor(options: ThreadStoreOptions = {}) {
    this.transport = options.transport ?? new HttpSseTransport();
    this.maxIdleConnections = Math.max(0, options.maxIdleConnections ?? 1);
    this.keepInFlightBackgroundStreams = options.keepInFlightBackgroundStreams ?? true;
    this.autoConnect = options.autoConnect ?? false;
    this.onConnected = options.onConnected;
    this.onReconnecting = options.onReconnecting;
    this.onCursorExpired = options.onCursorExpired;

    for (const entry of options.initialTabs ?? []) {
      const tabId = typeof entry === "string" ? entry : entry.tabId;
      const sessionId = typeof entry === "string" ? entry : entry.sessionId;
      this.ensureTabEntry(tabId, sessionId);
    }

    if (options.initialActiveTabId) {
      this.ensureTabEntry(
        options.initialActiveTabId,
        this.tabSessionMap[options.initialActiveTabId] ?? options.initialActiveTabId,
      );
      this.activeTabId = options.initialActiveTabId;
    } else if (this.openTabIds.length > 0) {
      this.activeTabId = this.openTabIds[0]!;
    }

    this.recomputeBackgroundStreams();
    if (this.autoConnect && this.activeTabId) {
      this.connectSession(this.getSessionIdForTab(this.activeTabId));
    }
  }

  getSessionIdForTab(tabId: string): string {
    return this.tabSessionMap[tabId] ?? tabId;
  }

  getSessionStore(sessionId: string): SessionStore {
    const existing = this.sessionsById[sessionId];
    if (existing) return existing;
    const store = new SessionStore(sessionId, this.transport);
    this.sessionsById = { ...this.sessionsById, [sessionId]: store };
    this.sessionMetaUnsubs.set(
      sessionId,
      store.subscribeSessionMeta(() => this.handleSessionMetaChange(sessionId)),
    );
    this.cachedGlobalSnapshot = null;
    return store;
  }

  getActiveSessionStore(): SessionStore | null {
    return this.activeTabId ? this.getSessionStore(this.getSessionIdForTab(this.activeTabId)) : null;
  }

  getSessionSnapshot(sessionId: string): SessionStreamState {
    return this.getSessionStore(sessionId).getSnapshot();
  }

  getThreadTurns(sessionId: string): ThreadTurn[] {
    const snapshot = this.getSessionStore(sessionId).getSnapshot();
    const turns: ThreadTurn[] = [];
    const byReq = new Map<string, ThreadTurn>();

    for (const msg of snapshot.messages) {
      const rid = msg.request_id;
      if (rid && byReq.has(rid)) {
        const turn = byReq.get(rid)!;
        if (msg.role === "user" && !turn.userMessage) turn.userMessage = msg;
        else if (msg.role === "assistant") {
          turn.assistantMessage = msg;
          turn.items = msg.parts;
          turn.status = msg.optimistic ? "pending" : "completed";
        }
        continue;
      }
      const turn: ThreadTurn = {
        id: msg.clientKey ?? msg.id,
        requestId: rid,
        userMessage: msg.role === "user" ? msg : null,
        assistantMessage: msg.role === "assistant" ? msg : null,
        items: msg.parts,
        status: msg.role === "assistant" ? "completed" : "pending",
      };
      if (rid) byReq.set(rid, turn);
      turns.push(turn);
    }

    if (turns.length > 0 && isInFlightStatus(snapshot.status)) {
      const last = turns[turns.length - 1]!;
      if (last.assistantMessage || snapshot.status === "running") last.status = "streaming";
    }
    return turns;
  }

  openTab(tabId: string, sessionId?: string, activate = false): void {
    const sid = sessionId ?? this.tabSessionMap[tabId] ?? tabId;
    const added = this.ensureTabEntry(tabId, sid);
    if ((activate || !this.activeTabId) && this.activeTabId !== tabId) {
      this.switchTab(tabId, { sessionId: sid });
      return;
    }
    if (added) this.notifyTabTopologyChanged();
  }

  closeTab(tabId: string): void {
    const idx = this.openTabIds.indexOf(tabId);
    if (idx === -1) return;
    const closedSid = this.getSessionIdForTab(tabId);
    const nextOpen = this.openTabIds.filter((id) => id !== tabId);
    this.openTabIds = nextOpen;
    this.tabSessionMap = omitKey(this.tabSessionMap, tabId);
    this.draftByTabId = omitKey(this.draftByTabId, tabId);
    this.scrollStateByTabId = omitKey(this.scrollStateByTabId, tabId);
    if (this.activeTabId === tabId) this.activeTabId = nextOpen[Math.min(idx, nextOpen.length - 1)] ?? "";
    if (!Object.values(this.tabSessionMap).includes(closedSid)) this.disconnectSession(closedSid);
    else this.disconnectUnused();
    this.notifyTabTopologyChanged();
  }

  switchTab(tabId: string, options: SwitchTabOptions = {}): void {
    const sid = options.sessionId ?? this.tabSessionMap[tabId] ?? tabId;
    const added = this.ensureTabEntry(tabId, sid);
    if (this.activeTabId === tabId && !added) {
      if (options.connect) this.connectSession(sid);
      return;
    }
    this.activeTabId = tabId;
    this.notifyTabTopologyChanged();
    if (options.connect ?? (this.autoConnect || this.connectionManagerEngaged)) {
      this.disconnectUnused();
      this.connectSession(sid);
    }
  }

  setTabDraft(
    tabId: string,
    patch: Partial<{ text: string; images: readonly DraftImageRef[]; editing: boolean }>,
  ): void {
    const prev = this.getTabDraftSnapshot(tabId);
    const nextText = patch.text ?? prev.text;
    const nextImages = patch.images ?? prev.images;
    const nextEditing = patch.editing ?? prev.editing;
    if (nextText === prev.text && nextEditing === prev.editing && imagesEqual(nextImages, prev.images)) {
      return;
    }
    this.draftByTabId = {
      ...this.draftByTabId,
      [tabId]: Object.freeze({
        text: nextText,
        images: nextImages === EMPTY_IMAGES ? EMPTY_IMAGES : Object.freeze([...nextImages]),
        editing: nextEditing,
      }),
    };
    this.cachedGlobalSnapshot = null;
    emitBucket(this.draftListeners, tabId);
    emitSet(this.globalListeners);
  }

  clearTabDraft(tabId: string): void {
    if (!(tabId in this.draftByTabId)) return;
    this.draftByTabId = omitKey(this.draftByTabId, tabId);
    this.cachedGlobalSnapshot = null;
    emitBucket(this.draftListeners, tabId);
    emitSet(this.globalListeners);
  }

  setTabScroll(tabId: string, patch: Partial<TabScrollState>): void {
    const prev = this.getTabScrollSnapshot(tabId);
    const nextScrollTop = patch.scrollTop ?? prev.scrollTop;
    const nextPinned = patch.isPinnedToBottom ?? prev.isPinnedToBottom;
    if (Object.is(nextScrollTop, prev.scrollTop) && nextPinned === prev.isPinnedToBottom) return;
    this.scrollStateByTabId = {
      ...this.scrollStateByTabId,
      [tabId]: Object.freeze({ scrollTop: nextScrollTop, isPinnedToBottom: nextPinned }),
    };
    this.cachedGlobalSnapshot = null;
    emitBucket(this.scrollListeners, tabId);
    emitSet(this.globalListeners);
  }

  connectSession(sessionId: string, options: ConnectSessionOptions = {}): () => void {
    this.connectionManagerEngaged = true;
    const existing = this.connections.get(sessionId);
    if (existing && !options.force) {
      existing.connectedAt = ++this.connectionClock;
      this.disconnectUnused();
      return () => this.disconnectSession(sessionId);
    }
    if (existing && options.force) this.disconnectSession(sessionId);

    const disconnect = this.getSessionStore(sessionId).connect({
      onConnected: () => this.onConnected?.(sessionId),
      onReconnecting: (attempt, delayMs, err) => this.onReconnecting?.(sessionId, attempt, delayMs, err),
      onCursorExpired: (err) => this.onCursorExpired?.(sessionId, err),
    });
    this.connections.set(sessionId, { sessionId, disconnect, connectedAt: ++this.connectionClock });
    this.disconnectUnused();
    return () => this.disconnectSession(sessionId);
  }

  disconnectSession(sessionId: string): void {
    const conn = this.connections.get(sessionId);
    if (!conn) return;
    this.connections.delete(sessionId);
    conn.disconnect();
  }

  disconnectUnused(options: DisconnectUnusedOptions = {}): void {
    const includeInFlight = options.includeInFlight ?? false;
    const activeSid = this.activeTabId ? this.getSessionIdForTab(this.activeTabId) : "";
    const idleCandidates: ManagedConnection[] = [];

    for (const conn of this.connections.values()) {
      if (conn.sessionId === activeSid) continue;
      const inFlight = isInFlightStatus(this.sessionsById[conn.sessionId]?.getSnapshot().status ?? "idle");
      if (inFlight && !includeInFlight && this.keepInFlightBackgroundStreams) continue;
      idleCandidates.push(conn);
    }

    const activeConn = activeSid ? this.connections.get(activeSid) : undefined;
    const activeIsIdle =
      activeConn !== undefined &&
      !isInFlightStatus(this.sessionsById[activeSid]?.getSnapshot().status ?? "idle");
    const allowedBgIdle = activeConn
      ? Math.max(0, this.maxIdleConnections - (activeIsIdle ? 1 : 0))
      : this.maxIdleConnections;

    if (idleCandidates.length <= allowedBgIdle) return;
    idleCandidates.sort((a, b) => a.connectedAt - b.connectedAt);
    for (let i = 0; i < idleCandidates.length - allowedBgIdle; i++) {
      this.disconnectSession(idleCandidates[i]!.sessionId);
    }
  }

  getActiveConnectionSessionIds(): string[] { return [...this.connections.keys()]; }
  isSessionConnected(sessionId: string): boolean { return this.connections.has(sessionId); }

  subscribeGlobal = (listener: VoidListener): (() => void) => subscribeSet(this.globalListeners, listener);
  getGlobalSnapshot = (): ThreadStoreSnapshot => (this.cachedGlobalSnapshot ??= Object.freeze({
    activeTabId: this.activeTabId,
    openTabIds: this.openTabIds,
    tabSessionMap: this.tabSessionMap,
    sessionsById: this.sessionsById,
    draftByTabId: this.draftByTabId,
    scrollStateByTabId: this.scrollStateByTabId,
    activeBackgroundStreams: this.activeBackgroundStreams,
    backgroundBusyCount: this.backgroundBusyCount,
  }));

  subscribeTabDraft = (tabId: string, listener: VoidListener): (() => void) =>
    subscribeBucket(this.draftListeners, tabId, listener);
  getTabDraftSnapshot = (tabId: string): TabDraftState => this.draftByTabId[tabId] ?? EMPTY_DRAFT;

  subscribeTabScroll = (tabId: string, listener: VoidListener): (() => void) =>
    subscribeBucket(this.scrollListeners, tabId, listener);
  getTabScrollSnapshot = (tabId: string): TabScrollState => this.scrollStateByTabId[tabId] ?? DEFAULT_SCROLL;

  subscribeActiveTabs = (listener: VoidListener): (() => void) => subscribeSet(this.activeTabsListeners, listener);
  getActiveTabsSnapshot = (): ActiveTabsSnapshot => (this.cachedActiveTabsSnapshot ??= Object.freeze({
    activeTabId: this.activeTabId,
    openTabIds: this.openTabIds,
    tabSessionMap: this.tabSessionMap,
    activeBackgroundStreams: this.activeBackgroundStreams,
  }));

  subscribeBackgroundBusyCount = (listener: VoidListener): (() => void) =>
    subscribeSet(this.backgroundBusyListeners, listener);
  getBackgroundBusyCountSnapshot = (): number => this.backgroundBusyCount;

  dispose(): void {
    for (const sid of [...this.connections.keys()]) this.disconnectSession(sid);
    for (const unsub of this.sessionMetaUnsubs.values()) unsub();
    this.sessionMetaUnsubs.clear();
    for (const store of Object.values(this.sessionsById)) store.dispose();
    this.globalListeners.clear();
    this.activeTabsListeners.clear();
    this.backgroundBusyListeners.clear();
    this.draftListeners.clear();
    this.scrollListeners.clear();
  }

  private ensureTabEntry(tabId: string, sessionId: string): boolean {
    const alreadyOpen = this.openTabIds.includes(tabId);
    const sameMapping = this.tabSessionMap[tabId] === sessionId;
    this.getSessionStore(sessionId);
    if (alreadyOpen && sameMapping) return false;
    if (!alreadyOpen) this.openTabIds = [...this.openTabIds, tabId];
    if (!sameMapping) this.tabSessionMap = { ...this.tabSessionMap, [tabId]: sessionId };
    return true;
  }

  private notifyTabTopologyChanged(): void {
    const { busyChanged } = this.recomputeBackgroundStreams();
    this.cachedGlobalSnapshot = null;
    this.cachedActiveTabsSnapshot = null;
    emitSet(this.globalListeners);
    emitSet(this.activeTabsListeners);
    if (busyChanged) emitSet(this.backgroundBusyListeners);
  }

  private handleSessionMetaChange(sessionId: string): void {
    const { tabsChanged, busyChanged } = this.recomputeBackgroundStreams();
    const status = this.sessionsById[sessionId]?.getSnapshot().status ?? "idle";
    if (!isInFlightStatus(status)) this.disconnectUnused();
    if (tabsChanged || busyChanged) {
      this.cachedGlobalSnapshot = null;
      if (tabsChanged) {
        this.cachedActiveTabsSnapshot = null;
        emitSet(this.activeTabsListeners);
      }
      if (busyChanged) emitSet(this.backgroundBusyListeners);
      emitSet(this.globalListeners);
    }
  }

  private recomputeBackgroundStreams(): { tabsChanged: boolean; busyChanged: boolean } {
    const nextBg: Record<string, boolean> = {};
    let nextBusyCount = 0;
    for (const tabId of this.openTabIds) {
      if (tabId === this.activeTabId) continue;
      const status = this.sessionsById[this.getSessionIdForTab(tabId)]?.getSnapshot().status ?? "idle";
      if (isInFlightStatus(status)) {
        nextBg[tabId] = true;
        nextBusyCount += 1;
      }
    }
    const tabsChanged = !boolRecordsEqual(this.activeBackgroundStreams, nextBg);
    const busyChanged = this.backgroundBusyCount !== nextBusyCount;
    if (tabsChanged) this.activeBackgroundStreams = Object.freeze(nextBg);
    if (busyChanged) this.backgroundBusyCount = nextBusyCount;
    return { tabsChanged, busyChanged };
  }
}

export function createThreadStore(options: ThreadStoreOptions = {}): ThreadStore {
  return new ThreadStore(options);
}
