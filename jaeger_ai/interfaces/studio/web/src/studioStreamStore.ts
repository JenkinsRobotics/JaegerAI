import { useCallback, useSyncExternalStore } from "react";
import type { PromptAttachment } from "@jaeger/ui-protocol";
import type { ActivityEvent } from "./Activity";
import type { DraftImage } from "./chat/Composer";
import {
  closeAllManagedGatewayStreams,
  fetchGatewayMessages,
  reconnectManagedGatewayStreams,
  syncManagedGatewayStreams,
  type GatewayStreamCallbacks,
} from "./gatewayStreamManager";
import type { ScrollSnapshot } from "./useStickToBottom";
import type { Turn } from "./types";

export interface StudioTurn extends Turn {
  clientKey: string;
}

export interface ActiveStreamTurn {
  clientKey: string;
  requestId: string;
  user: string;
  answer: string;
  error?: string;
}

export interface SessionSlice {
  sessionId: string;
  turns: StudioTurn[];
  activeTurn: ActiveStreamTurn | null;
  feed: ActivityEvent[];
  feedByRequest: Map<string, ActivityEvent[]>;
  lastSeq: number;
  streaming: boolean;
  draft: string;
  images: DraftImage[];
  attachments: PromptAttachment[];
  scroll: ScrollSnapshot;
  foldTurnId: number;
  hasFoldInit: boolean;
  earlierShown: number;
  clientKeyByReq: Map<string, string>;
  optimisticCommitted: Map<string, StudioTurn>;
  historyLoaded: boolean;
}

export interface StoreSnapshot {
  activeSession: string;
  backendSession: string;
  activeSlice: SessionSlice;
  streamingSessions: ReadonlySet<string>;
}

const DEFAULT_SCROLL: ScrollSnapshot = { scrollTop: 0, isPinnedToBottom: true };
const EMPTY_FEED: ActivityEvent[] = [];

let activeSession = "";
let backendSession = "";
let deferredSelectSession = "";
let syntheticTurnId = -1;
let clientSeq = 0;

const sessions = new Map<string, SessionSlice>();
const storeListeners = new Set<() => void>();
const leafListeners = new Map<string, Set<() => void>>();
const pendingDeltas = new Map<string, string>();
let rafHandle: number | null = null;
let cachedSnapshot: StoreSnapshot | null = null;

function createSlice(sessionId: string): SessionSlice {
  return {
    sessionId,
    turns: [],
    activeTurn: null,
    feed: [],
    feedByRequest: new Map(),
    lastSeq: 0,
    streaming: false,
    draft: "",
    images: [],
    attachments: [],
    scroll: { ...DEFAULT_SCROLL },
    foldTurnId: 0,
    hasFoldInit: false,
    earlierShown: 0,
    clientKeyByReq: new Map(),
    optimisticCommitted: new Map(),
    historyLoaded: false,
  };
}

export function getOrCreateSlice(sessionId: string): SessionSlice {
  const key = sessionId || "__boot__";
  let slice = sessions.get(key);
  if (!slice) {
    slice = createSlice(key);
    sessions.set(key, slice);
  }
  return slice;
}

export function adoptBootDraftIfAny(targetSessionId: string): void {
  const boot = sessions.get("__boot__");
  if (!boot || !targetSessionId) return;
  const target = getOrCreateSlice(targetSessionId);
  if (boot.draft && !target.draft) target.draft = boot.draft;
  if (boot.images.length && !target.images.length) target.images = boot.images;
  if (boot.attachments.length && !target.attachments.length) target.attachments = boot.attachments;
  sessions.delete("__boot__");
}

function leafKey(sessionId: string, requestId: string): string {
  return `${sessionId || "__boot__"}::${requestId}`;
}

function emitStore(): void {
  cachedSnapshot = null;
  for (const fn of [...storeListeners]) {
    try { fn(); } catch { /* isolate */ }
  }
}

function emitLeaf(key: string): void {
  const listeners = leafListeners.get(key);
  if (!listeners) return;
  for (const fn of [...listeners]) {
    try { fn(); } catch { /* isolate */ }
  }
}

function flushPendingDeltas(): void {
  rafHandle = null;
  if (pendingDeltas.size === 0) return;
  const entries = [...pendingDeltas.entries()];
  pendingDeltas.clear();
  for (const [key, delta] of entries) {
    const sep = key.indexOf("::");
    const sid = key.slice(0, sep);
    const rid = key.slice(sep + 2);
    const slice = getOrCreateSlice(sid);
    if (slice.activeTurn && slice.activeTurn.requestId === rid) {
      slice.activeTurn = { ...slice.activeTurn, answer: slice.activeTurn.answer + delta };
    }
    emitLeaf(key);
  }
}

function flushKeyNow(sessionId: string, requestId: string): void {
  const key = leafKey(sessionId, requestId);
  const delta = pendingDeltas.get(key);
  if (!delta) return;
  pendingDeltas.delete(key);
  const slice = getOrCreateSlice(sessionId);
  if (slice.activeTurn && slice.activeTurn.requestId === requestId) {
    slice.activeTurn = { ...slice.activeTurn, answer: slice.activeTurn.answer + delta };
  }
}

function scheduleRafFlush(): void {
  if (rafHandle !== null) return;
  if (typeof requestAnimationFrame === "function") {
    rafHandle = requestAnimationFrame(flushPendingDeltas);
  } else {
    rafHandle = setTimeout(flushPendingDeltas, 16) as unknown as number;
  }
}

function assignClientKey(slice: SessionSlice, requestId: string, fallbackId?: number): string {
  if (requestId) {
    const existing = slice.clientKeyByReq.get(requestId);
    if (existing) return existing;
    const key = `turn_${requestId}`;
    slice.clientKeyByReq.set(requestId, key);
    return key;
  }
  if (fallbackId !== undefined) return `hist_${fallbackId}`;
  return `live_${++clientSeq}`;
}

export function getStoreSnapshot(): StoreSnapshot {
  if (cachedSnapshot) return cachedSnapshot;
  const streaming = new Set<string>();
  for (const [sid, slice] of sessions.entries()) {
    if (slice.streaming) streaming.add(sid);
  }
  cachedSnapshot = {
    activeSession,
    backendSession,
    activeSlice: getOrCreateSlice(activeSession),
    streamingSessions: streaming,
  };
  return cachedSnapshot;
}

export function subscribeStore(listener: () => void): () => void {
  storeListeners.add(listener);
  return () => { storeListeners.delete(listener); };
}

export function useStudioStore(): StoreSnapshot {
  return useSyncExternalStore(subscribeStore, getStoreSnapshot, getStoreSnapshot);
}

export function useStreamingLeafText(sessionId: string, requestId: string, fallbackText: string, isLive: boolean): string {
  const key = leafKey(sessionId, requestId);
  const subscribe = useCallback((listener: () => void) => {
    if (!isLive || !requestId) return () => {};
    let set = leafListeners.get(key);
    if (!set) {
      set = new Set();
      leafListeners.set(key, set);
    }
    set.add(listener);
    return () => {
      set?.delete(listener);
      if (set && set.size === 0) leafListeners.delete(key);
    };
  }, [isLive, key, requestId]);
  const getSnap = useCallback(() => {
    if (!isLive) return fallbackText;
    const slice = getOrCreateSlice(sessionId);
    if (slice.activeTurn && slice.activeTurn.requestId === requestId) {
      return slice.activeTurn.answer;
    }
    return fallbackText;
  }, [fallbackText, isLive, requestId, sessionId]);
  return useSyncExternalStore(subscribe, getSnap, getSnap);
}

export const getActiveSessionId = () => activeSession;
export const getBackendSessionId = () => backendSession;
export const getDeferredSelectSession = () => deferredSelectSession;
export const setDeferredSelectSession = (sid: string) => { deferredSelectSession = sid; };

export function setActiveSession(sessionId: string): void {
  if (!sessionId || sessionId === activeSession) return;
  getOrCreateSlice(sessionId);
  activeSession = sessionId;
  emitStore();
}

export function setBackendSession(sessionId: string): void {
  if (sessionId) getOrCreateSlice(sessionId);
  backendSession = sessionId;
}

export function setDraftForSession(sessionId: string, value: string): void {
  const slice = getOrCreateSlice(sessionId);
  if (slice.draft === value) return;
  slice.draft = value;
  emitStore();
}

export function updateImagesForSession(sessionId: string, update: (current: DraftImage[]) => DraftImage[]): void {
  const slice = getOrCreateSlice(sessionId);
  slice.images = update(slice.images);
  emitStore();
}

export function updateAttachmentsForSession(
  sessionId: string,
  update: (current: PromptAttachment[]) => PromptAttachment[],
): void {
  const slice = getOrCreateSlice(sessionId);
  slice.attachments = update(slice.attachments);
  emitStore();
}

export function setSessionStreaming(sessionId: string, streaming: boolean): void {
  const slice = getOrCreateSlice(sessionId);
  if (slice.streaming === streaming) return;
  slice.streaming = streaming;
  emitStore();
}

export function saveScrollForSession(sessionId: string, scroll: ScrollSnapshot): void {
  getOrCreateSlice(sessionId).scroll = scroll;
}

export function setEarlierShownForSession(sessionId: string, updater: (n: number) => number): void {
  const slice = getOrCreateSlice(sessionId);
  const next = updater(slice.earlierShown);
  if (next === slice.earlierShown) return;
  slice.earlierShown = next;
  emitStore();
}

export function startActiveTurn(sessionId: string, requestId: string, userText: string): void {
  const slice = getOrCreateSlice(sessionId);
  const rid = requestId || `req_${++clientSeq}`;
  const existing = slice.activeTurn;
  if (existing && existing.requestId === rid) {
    if (userText && !existing.user) {
      slice.activeTurn = { ...existing, user: userText };
      emitStore();
    }
    return;
  }
  const clientKey = assignClientKey(slice, rid);
  slice.activeTurn = { clientKey, requestId: rid, user: userText, answer: "" };
  slice.streaming = true;
  emitStore();
}

export function appendStreamDelta(sessionId: string, requestId: string, delta: string): void {
  if (!delta) return;
  const slice = getOrCreateSlice(sessionId);
  const rid = requestId || slice.activeTurn?.requestId || `req_${++clientSeq}`;
  if (!slice.activeTurn || slice.activeTurn.requestId !== rid) {
    const clientKey = assignClientKey(slice, rid);
    slice.activeTurn = { clientKey, requestId: rid, user: slice.activeTurn?.user || "", answer: "" };
    slice.streaming = true;
    emitStore();
  }
  const key = leafKey(sessionId, rid);
  pendingDeltas.set(key, (pendingDeltas.get(key) ?? "") + delta);
  scheduleRafFlush();
}

export function replaceStreamAnswer(sessionId: string, requestId: string, text: string): void {
  const slice = getOrCreateSlice(sessionId);
  const rid = requestId || slice.activeTurn?.requestId || "";
  if (!rid || !slice.activeTurn || slice.activeTurn.requestId !== rid) return;
  pendingDeltas.delete(leafKey(sessionId, rid));
  slice.activeTurn = { ...slice.activeTurn, answer: text };
  emitLeaf(leafKey(sessionId, rid));
}

export function completeActiveTurn(
  sessionId: string,
  requestId: string,
  opts: { content?: string; outcome?: string; error?: string } = {},
): void {
  const slice = getOrCreateSlice(sessionId);
  const rid = requestId || slice.activeTurn?.requestId || "";
  if (rid) flushKeyNow(sessionId, rid);

  const active = slice.activeTurn;
  const matchesActive = active && (!rid || active.requestId === rid);
  const streamedAnswer = matchesActive ? active.answer : "";
  const finalContent = (opts.content || "").trim();
  const resolvedAnswer = finalContent
    ? (finalContent.startsWith(streamedAnswer) || finalContent.length >= streamedAnswer.length * 0.6
      ? opts.content!
      : streamedAnswer || opts.content!)
    : streamedAnswer;

  if (matchesActive && (resolvedAnswer || opts.error || active.user)) {
    const committed: StudioTurn = {
      id: syntheticTurnId--,
      request_id: active.requestId || undefined,
      clientKey: active.clientKey,
      user: active.user,
      answer: resolvedAnswer,
      outcome: opts.outcome || "completed",
      error: opts.error,
    };
    const existingIdx = committed.request_id
      ? slice.turns.findIndex(t => t.request_id === committed.request_id)
      : -1;
    if (existingIdx >= 0) {
      const nextTurns = slice.turns.slice();
      nextTurns[existingIdx] = { ...committed, id: slice.turns[existingIdx].id };
      slice.turns = nextTurns;
    } else {
      slice.turns = [...slice.turns, committed];
    }
    if (committed.request_id) slice.optimisticCommitted.set(committed.request_id, committed);
  }

  if (matchesActive) slice.activeTurn = null;
  slice.streaming = false;
  if (rid) emitLeaf(leafKey(sessionId, rid));
  emitStore();
}

export function pushFeedEvent(sessionId: string, ev: ActivityEvent): void {
  const slice = getOrCreateSlice(sessionId);
  const prev = slice.feed[slice.feed.length - 1];
  const mergeThinking = (a: ActivityEvent | undefined, chunk: string) =>
    chunk.trim() === "Thinking…" ? a?.text || chunk : a?.text === "Thinking…" ? chunk : `${a?.text || ""}${chunk}`;

  slice.feed = ev.event === "thinking" && prev?.event === "thinking" && prev.request_id === ev.request_id
    ? [...slice.feed.slice(0, -1), { ...prev, text: mergeThinking(prev, ev.text || "") }]
    : [...slice.feed, ev].slice(-500);

  if (ev.request_id) {
    const prevReq = slice.feedByRequest.get(ev.request_id) ?? EMPTY_FEED;
    const prevReqLast = prevReq[prevReq.length - 1];
    const nextMap = new Map(slice.feedByRequest);
    nextMap.set(
      ev.request_id,
      ev.event === "thinking" && prevReqLast?.event === "thinking"
        ? [...prevReq.slice(0, -1), { ...prevReqLast, text: mergeThinking(prevReqLast, ev.text || "") }]
        : [...prevReq, ev],
    );
    slice.feedByRequest = nextMap;
  }
  emitStore();
}

function turnsStructurallyEqual(a: StudioTurn[], b: StudioTurn[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    const x = a[i];
    const y = b[i];
    if (x.id !== y.id || x.clientKey !== y.clientKey || x.request_id !== y.request_id ||
      x.user !== y.user || x.answer !== y.answer || x.outcome !== y.outcome || x.error !== y.error) {
      return false;
    }
  }
  return true;
}

export function reconcileServerTurns(
  sessionId: string,
  serverTurns: Turn[],
  options?: { feed?: ActivityEvent[]; isMainChat?: boolean },
): void {
  const slice = getOrCreateSlice(sessionId);
  const existingById = new Map<number, StudioTurn>();
  const existingByReq = new Map<string, StudioTurn>();
  for (const t of slice.turns) {
    existingById.set(t.id, t);
    if (t.request_id) existingByReq.set(t.request_id, t);
  }

  const seenReqs = new Set<string>();
  const nextTurns: StudioTurn[] = serverTurns.map(t => {
    const rid = t.request_id || "";
    if (rid) seenReqs.add(rid);
    const prev = (rid ? existingByReq.get(rid) : undefined) ?? existingById.get(t.id);
    const clientKey = prev?.clientKey ?? assignClientKey(slice, rid, t.id);
    if (prev && prev.id === t.id && prev.user === t.user && prev.answer === t.answer &&
      prev.outcome === t.outcome && prev.error === t.error && prev.clientKey === clientKey) {
      return prev;
    }
    return { ...t, clientKey };
  });

  for (const [rid, opt] of slice.optimisticCommitted.entries()) {
    if (seenReqs.has(rid)) slice.optimisticCommitted.delete(rid);
    else if (!slice.activeTurn || slice.activeTurn.requestId !== rid) nextTurns.push(opt);
  }

  let changed = false;
  if (!turnsStructurallyEqual(slice.turns, nextTurns)) {
    slice.turns = nextTurns;
    changed = true;
  }
  if (!slice.hasFoldInit) {
    slice.foldTurnId = options?.isMainChat ? (serverTurns.at(-1)?.id ?? 0) : 0;
    slice.hasFoldInit = true;
    changed = true;
  }
  if (options?.feed) {
    const sameFeed = slice.feed.length === options.feed.length &&
      slice.feed[slice.feed.length - 1]?.id === options.feed[options.feed.length - 1]?.id;
    if (!sameFeed) {
      slice.feed = options.feed;
      const nextMap = new Map<string, ActivityEvent[]>();
      for (const ev of options.feed) {
        if (!ev.request_id) continue;
        const arr = nextMap.get(ev.request_id) ?? [];
        arr.push(ev);
        nextMap.set(ev.request_id, arr);
      }
      for (const [rid, arr] of nextMap.entries()) {
        const prevArr = slice.feedByRequest.get(rid);
        if (prevArr && prevArr.length === arr.length && prevArr[prevArr.length - 1]?.id === arr[arr.length - 1]?.id) {
          nextMap.set(rid, prevArr);
        }
      }
      slice.feedByRequest = nextMap;
      changed = true;
    }
  }
  slice.historyLoaded = true;
  if (changed) emitStore();
}

export async function fetchGatewaySessionHistory(sessionId: string): Promise<void> {
  const converted = await fetchGatewayMessages(sessionId);
  if (converted) {
    reconcileServerTurns(sessionId, converted, { isMainChat: sessionId === "gateway-sess_jaeger_chat" });
  }
}

let externalCallbacks = { onComplete: (_sid: string) => {}, onBotEvent: () => {} };

export function configureGatewayStreamCallbacks(callbacks: {
  onComplete: (sessionId: string) => void;
  onBotEvent: () => void;
}): void {
  externalCallbacks = callbacks;
}

const streamBridge: GatewayStreamCallbacks = {
  getLastSeq: (sid) => getOrCreateSlice(sid).lastSeq,
  setLastSeq: (sid, seq) => { getOrCreateSlice(sid).lastSeq = seq; },
  isStreaming: (sid) => getOrCreateSlice(sid).streaming,
  getActiveSession: () => activeSession,
  onRunStarted: (sid, rid, prompt) => startActiveTurn(sid, rid, prompt),
  onTextDelta: (sid, rid, delta) => appendStreamDelta(sid, rid, delta),
  onRunFinished: (sid, rid, opts) => {
    completeActiveTurn(sid, rid, opts);
    externalCallbacks.onComplete(sid);
  },
  onBotEvent: () => externalCallbacks.onBotEvent(),
};

export const syncActiveGatewayStreams = (viewed: string, onChat: boolean) =>
  syncManagedGatewayStreams(viewed, onChat, streamBridge);
export const reconnectActiveGatewayStreams = () => reconnectManagedGatewayStreams(streamBridge);
export const closeAllGatewayStreams = () => closeAllManagedGatewayStreams();
