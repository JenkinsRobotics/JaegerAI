import { addDeviceInput, deviceActions } from '../shell/deviceActions.ts';
import { modelTitle } from '../gateway/modelCatalog.ts';
import { WorkspaceDock } from './WorkspaceDock.tsx';
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode, type RefObject } from 'react';
import { Smartphone, AudioLines, ChevronDown, Mic, Plus, FileText, FolderOpen, Link, Check, ListPlus, CornerUpRight, Square, X } from 'lucide-react';
import { ComposerLens, SendButton } from './ChatSurface.tsx';
import { createPortal } from 'react-dom';
import type { Gateway } from '../gateway/index.ts';
import { BarModels } from './BarModels.tsx';
import { useBarVoice } from './BarVoice.tsx';
import { type Attachment, safeLink, withAttachments } from './bar.ts';
import './bar.css';
import { isStreaming, type ChatState } from './state.ts';
import type { ModelInfo, RoutingInfo, SessionInteractiveMode, SlashCommandSpec } from '../gateway/index.ts';
import { effortLevels, effectiveEffort, fullEffortLabel as effortLabel, effortNeedsSave, effortTitle, visibleEffort, type Effort, type EffortSave } from './composer-model.ts';
import { composerDraftStore, type QueuedMessage } from './composer-store.ts';
import { decideQueueDrain } from './queue-drain.ts';
import './composer.css';

export type ComposerProps = {
  agentName?: string;
  state: ChatState;
  simple?: boolean;
  api?: Gateway['composer'];
  onDefault?: () => Promise<boolean>;
  onRefresh: () => Promise<void>;
  disabled?: boolean;
  focusRef?: RefObject<HTMLTextAreaElement>;
  onSend: (text: string, images: string[], inputId?: string) => Promise<boolean> | void;
  onStop: () => void;
  /** True while startup has not selected a chat yet. Sending stays off so the draft is not lost. */
  holdSend?: boolean;
  onPickModel: (modelId: string, effort?: Effort, pair?: import('../gateway/conversation-types.ts').WorkerPair|null) => Promise<boolean>;
  onOpenModels?: () => Promise<ModelInfo[]>;
  /** Pin the current model and its effort to this chat. */
  onSetEffort?: (effort: Effort) => Promise<boolean> | boolean | void;
  /** Optional pinned delegative plan/steering bar docked cleanly above the floating lens. */
  planBar?: ReactNode;
  /** Optional workspace & worktree target bar docked flush above the composer input. */
  workspaceBar?: ReactNode;
  /** Canonical slash commands from `GET /v1/commands` (falls back to built-in SLASH_COMMANDS). */
  commands?: ReadonlyArray<SlashCommandSpec>;
  /** Optional discovered workspace/global skills for inline `/<skill>` autocomplete anywhere in a prompt. */
  skills?: ReadonlyArray<{ name: string; description?: string }>;
  /** Switch per-session interactive mode ('agent' | 'plan' | 'chat'). */
  onSetSessionMode?: (mode: SessionInteractiveMode) => Promise<boolean> | void;
  /** Group room members for `@agent` mention autocomplete. */
  groupMembers?: ReadonlyArray<{ id: string; name: string }>;
  /** Active reply-to message target in group chats. */
  replyTo?: { messageId: string; senderId: string; senderName: string; excerpt: string } | null;
  onClearReplyTo?: () => void;
};

const MAX_IMAGES = 4;
const MAX_IMAGE_BYTES = 6 * 1024 * 1024;

/** Read an image file as a data URL. Resolves to null for anything too large or not a picture. */
export function fileToDataUrl(file: File, maxBytes = MAX_IMAGE_BYTES): Promise<string | null> {
  if (!file.type.startsWith('image/') || file.size > maxBytes) return Promise.resolve(null);
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null);
    reader.onabort = reader.onerror = () => resolve(null);
    reader.readAsDataURL(file);
  });
}

const CONTEXT_MENTIONS: ReadonlyArray<{ token: string; label: string; hint: string }> = [
  { token: '@file:', label: '@file', hint: 'Reference a workspace file path' },
  { token: '@diff ', label: '@diff', hint: 'Include current workspace diff' },
  { token: '@symbol:', label: '@symbol', hint: 'Reference a function or class symbol' },
  { token: '@terminal ', label: '@terminal', hint: 'Reference recent terminal output' },
];

type SlashMenuItem = { token: string; label: string; hint: string; immediate?: boolean };

const SLASH_COMMANDS: ReadonlyArray<SlashMenuItem> = [
  { token: '/goal ', label: '/goal', hint: 'Save goal & drive multi-step execution until verified' },
  { token: '/plan ', label: '/plan', hint: 'Create a step-by-step plan before coding (or read-only mode)' },
  { token: '/teamwork ', label: '/teamwork', hint: 'Coordinate Tier-1 native specialist agents in parallel' },
  { token: '/boost ', label: '/boost', hint: 'Deep-thinking, multi-perspective pass with verification' },
  { token: '/grill-me ', label: '/grill-me', hint: 'Interactive design interview before building' },
  { token: '/fix ', label: '/fix', hint: 'Diagnose, repair, test and verify locally' },
  { token: '/ship ', label: '/ship', hint: 'Build, deploy locally and verify' },
  { token: '/audit ', label: '/audit', hint: 'Inspect system health and report risks' },
  { token: '/debug ', label: '/debug', hint: 'Reproduce and isolate a problem' },
  { token: '/qa ', label: '/qa', hint: 'Test the running app' },
  { token: '/review ', label: '/review', hint: 'Defect-first code review of diff or target scope' },
  { token: '/schedule ', label: '/schedule', hint: 'Schedule a recurring or one-shot job / check-back' },
  { token: '/learn ', label: '/learn', hint: 'Persist a correction, rule, or reusable skill' },
  { token: '/agents', label: '/agents', hint: 'List Tier-1 native agents & Tier-2/3 runners', immediate: true },
  { token: '/compact', label: '/compact', hint: 'Compact session context into a summary', immediate: true },
  { token: '/diff', label: '/diff', hint: 'Show uncommitted file edits', immediate: true },
  { token: '/model ', label: '/model', hint: 'Show or switch active model' },
  { token: '/effort ', label: '/effort', hint: 'Show or set reasoning effort' },
  { token: '/status', label: '/status', hint: 'Show live Gateway, model, and session status', immediate: true },
  { token: '/help', label: '/help', hint: 'List all slash commands', immediate: true },
];

export function Composer({ agentName = 'Jaeger', state, simple, api, onDefault, onRefresh, disabled, focusRef, onSend, onStop, holdSend = false, onPickModel, onOpenModels, onSetEffort, planBar, workspaceBar, commands = [], skills = [], onSetSessionMode, groupMembers = [], replyTo = null, onClearReplyTo }: ComposerProps) {
  const sid = state.sessionId;
  // BUG-015: restore this session's persisted queued messages on mount and on session switch.
  // Declared before the store subscription reads the draft so the first render already sees them.
  // Restoration only fills a session that has not been read yet, so switching sessions never
  // writes the previous session's in-memory queue over the new session's stored queue.
  composerDraftStore.restoreQueuedMessages(sid);
  const draft = useSyncExternalStore(
    composerDraftStore.subscribe,
    () => composerDraftStore.get(sid),
  );
  const { text, images, docs, queue } = draft;

  const setText = (next: string | ((prev: string) => string)) => {
    composerDraftStore.update(sid, (prev) => {
      const val = typeof next === 'function' ? next(prev.text) : next;
      return val === prev.text ? prev : { ...prev, text: val };
    });
  };
  const setImages = (next: string[] | ((prev: string[]) => string[])) => {
    composerDraftStore.update(sid, (prev) => {
      const val = typeof next === 'function' ? next(prev.images) : next;
      return val === prev.images ? prev : { ...prev, images: val };
    });
  };
  const attach = (next: Attachment[] | ((prev: Attachment[]) => Attachment[])) => {
    composerDraftStore.update(sid, (prev) => {
      const val = typeof next === 'function' ? next(prev.docs) : next;
      return val === prev.docs ? prev : { ...prev, docs: val };
    });
  };
  const enqueue = (next: typeof queue | ((prev: typeof queue) => typeof queue)) => {
    composerDraftStore.update(sid, (prev) => {
      const val = typeof next === 'function' ? next(prev.queue) : next;
      return val === prev.queue ? prev : { ...prev, queue: val };
    });
  };

  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState('');
  const [effortSave, setEffortSave] = useState<EffortSave | null>(null);
  const [menu, open] = useState('');
  const [url, link] = useState('');
  const [reading, read] = useState(false);
  const [slashIdx, setSlashIdx] = useState(0);
  const [slashDismissed, setSlashDismissed] = useState(false);

  const file = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const owned = useRef<HTMLTextAreaElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const textarea = focusRef ?? owned;

  const streaming = isStreaming(state);
  // D2: a turn waiting on an approval or clarification is still busy, although isStreaming is false.
  const awaitingApproval = state.turnState === 'waiting_approval' || state.openRequest !== null;
  const offline = !!disabled;
  const current = currentModel(state.models, state.routing);
  const active = state.models.find(m => m.id === state.routing?.primary);
  const levels = effortLevels(active);
  const compactName = current.replace(/^Claude /, '').replace(/^Gemini Orchestrator \((.+)\)$/, '$1 Orch.');
  const savedEffort = effectiveEffort(levels, state.routing?.session_effort || active?.options?.effort || state.routing?.reasoning_effort);
  useEffect(() => { setEffortSave(null); }, [sid, active?.id]);
  const shownEffort = visibleEffort(savedEffort, effortSave);
  const prompt = withAttachments(text, docs) || (images.length ? 'Describe the attached images.' : '');
  const voice = useBarVoice(state, api, setNotice, (s) => { setText((t) => (t ? t + ' ' + s : s)); textarea.current?.focus(); }, (s) => onSend(s, []), onStop);
  const lock = reading || sending || offline;

  const session = useRef(sid);
  useEffect(() => {
    if (session.current !== sid) {
      session.current = sid;
      open('');
    }
  }, [sid]);

  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(''), 5000);
    return () => clearTimeout(t);
  }, [notice]);

  useLayoutEffect(() => {
    const el = textarea.current;
    if (!el) return;
    function fit() {
      if (!el) return;
      el.style.height = '36px';
      el.style.height = Math.min(220, el.scrollHeight) + 'px';
      if (document.activeElement === el && el.selectionStart === el.value.length) {
        el.scrollTop = el.scrollHeight;
      }
    }
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [text, textarea]);

  function recordCaret(el: HTMLTextAreaElement) {
    composerDraftStore.patch(sid, {
      selectionStart: el.selectionStart ?? el.value.length,
      selectionEnd: el.selectionEnd ?? el.value.length,
    });
  }

  function close() { open(''); anchor.current?.focus({ preventScroll: true }); }
  function toggle(name: string, el: HTMLButtonElement) { anchor.current = el; open(menu === name ? '' : name); }

  useLayoutEffect(() => {
    const box = popup.current;
    const el = anchor.current;
    if (!menu || !box || !el) return;
    function place() {
      if (!el || !box) return;
      const b = el.getBoundingClientRect();
      box.style.left = Math.max(6, Math.min(innerWidth - box.offsetWidth - 6, menu === 'attach' || menu === 'link' ? b.left : b.right - box.offsetWidth)) + 'px';
      const edge = el.closest('.nx-chat-composer-row')?.getBoundingClientRect() ?? b;
      const above = edge.top > innerHeight - edge.bottom;
      box.style.maxHeight = Math.max(72, (above ? edge.top : innerHeight - edge.bottom) - 14) + 'px';
      box.style.bottom = above ? innerHeight - edge.top + 6 + 'px' : 'auto';
      box.style.top = above ? 'auto' : edge.bottom + 6 + 'px';
    }
    function outside(e: Event) { if (!box?.contains(e.target as Node) && !el?.contains(e.target as Node)) open(''); }
    function key(e: globalThis.KeyboardEvent) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (!box || !['ArrowDown', 'ArrowUp'].includes(e.key) || e.target instanceof HTMLSelectElement) return;
      const list = menu === 'models' && (e.target as HTMLElement)?.closest('.nb-search input,.mp-pick');
      const buttons = Array.from(box.querySelectorAll<HTMLButtonElement>(list ? '.mp-pick:not(:disabled)' : 'button:not(:disabled)'));
      if (!buttons.length) return;
      e.preventDefault();
      const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
      if (i < 0 && e.key === 'ArrowUp') { buttons.at(-1)?.focus(); return; }
      buttons[(i + (e.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length].focus();
    }
    place();
    box.querySelector<HTMLElement>('input,button[aria-selected=true],button:not(:disabled)')?.focus({ preventScroll: true });
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', outside, true);
    document.addEventListener('keydown', key, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside, true);
      document.removeEventListener('keydown', key, true);
    };
  }, [menu]);

  async function add(files: File[]) {
    if (reading || !files.length) return;
    const next: Attachment[] = [];
    const pics: string[] = [];
    let bytes = docs.reduce((n, d) => n + d.body.length, 0);
    let skipped = 0;
    read(true);
    try {
      for (const f of files) {
        const path = f.webkitRelativePath || f.name;
        if (/(^|\/)\.|(^|\/)(node_modules|id_rsa|id_ed25519)(\/|$)|\.(pem|key|p12)$/i.test(path)) { skipped++; continue; }
        if (f.type.startsWith('image/') && pics.length + images.length < MAX_IMAGES) {
          const data = await fileToDataUrl(f);
          if (data) { pics.push(data); continue; }
        }
        if ((f.type.startsWith('text/') || /\.(txt|csv|md|json|tsx?|jsx?|py|go|rs|yaml|yml|log|css|html|xml|sh)$/i.test(path)) && bytes + f.size <= 64000 && docs.length + next.length < 24) {
          const body = await f.text();
          if (!body.includes('\0')) { bytes += f.size; next.push({ name: path, body }); continue; }
        }
        skipped++;
      }
      if (session.current !== sid) return;
      attach((a) => [...a, ...next]);
      setImages((a) => [...a, ...pics]);
      if (skipped) setNotice(`Skipped ${skipped} unsupported, hidden or oversized files. Up to 4 images (6 MB each) and 24 text files (64 KB total).`);
    } catch {
      setNotice('Could not read the selected files.');
    } finally {
      read(false);
    }
  }

  const clear = () => { composerDraftStore.clearSent(sid, draft); };
  const last = state.rows.at(-1);
  const [draining, setDraining] = useState(false);
  const awaiting = useRef<string | null>(null);
  const queuedAfterRowId = useRef<string | null>(null);
  const inFlight = useRef<QueuedMessage | null>(null);
  // N2: the paused flag lives in the draft store and is persisted with the queue, so a queue
  // paused by a failed delivery, a stopped/failed reply or Stop stays paused across a reload.
  const paused = draft.queuePaused === true;
  const pause = (value: boolean) => { composerDraftStore.setQueuePaused(sid, value); };
  const anchorSid = useRef(sid);

  useEffect(() => {
    if (anchorSid.current !== sid) {
      // Session switch: drop the previous session's drain anchor. A queue restored for the new
      // session is then treated like a queue restored after a reload (D1).
      anchorSid.current = sid;
      awaiting.current = null;
      queuedAfterRowId.current = null;
    }
    if (!queue.length) { if (paused) pause(false); awaiting.current = null; queuedAfterRowId.current = null; return; }
    if (state.pending?.requestId && !paused) awaiting.current = state.pending.requestId;
    else if (streaming && !paused && !awaiting.current) {
      awaiting.current = '__pending__';
      queuedAfterRowId.current = last?.id ?? null;
    }
    else if (awaitingApproval && !paused && !awaiting.current) {
      // D2: anchor the queue to a turn that is waiting for approval/clarification too.
      awaiting.current = '__pending__';
      queuedAfterRowId.current = last?.id ?? null;
    }
    if (!streaming && !awaitingApproval && last?.kind === 'reply' && last.status !== 'complete' && !paused) pause(true);
  }, [queue, state.pending, last, paused, streaming, awaitingApproval, sid]);

  useEffect(() => {
    const item = queue[0];
    const decision = decideQueueDrain({
      head: item ? { sid: item.sid ?? '' } : undefined,
      sid: sid ?? '',
      queueLength: queue.length,
      paused,
      streaming,
      awaitingApproval,
      lock,
      holdSend,
      draining,
      inFlight: inFlight.current !== null,
      last,
      awaiting: awaiting.current,
      queuedAfterRowId: queuedAfterRowId.current,
    });
    if (!decision.drain) {
      if (decision.pause) pause(true);
      return;
    }
    if (!item) return;
    // Same anchor update as before (BUG-013): with more items queued, wait for the next reply.
    const hasMore = queue.length > 1;
    awaiting.current = hasMore ? '__pending__' : null;
    if (!last) return;
    queuedAfterRowId.current = hasMore ? last.id : null;
    inFlight.current = item;
    setDraining(true);
    void composerDraftStore.deliverHead(item, () => onSend(item.prompt, item.images, item.inputId))
      .catch(() => false)
      .then(accepted => {
        if (!accepted && session.current === sid) {
          pause(true);
          setNotice('Delivery not confirmed. Check the conversation before resending.');
        }
      }).finally(() => { inFlight.current = null; setDraining(false); });
  }, [last, queue, sid, streaming, awaitingApproval, lock, holdSend, onSend, paused, draining]);

  async function submit(steer = false) {
    if (holdSend) { setNotice('Chat is still opening. Your draft is kept.'); return; }
    if (!prompt || lock) return;
    const outboundPrompt = replyTo
      ? `> [Reply to @${replyTo.senderId} · ${replyTo.senderName} (msg:${replyTo.messageId})]: ${replyTo.excerpt.replace(/\n+/g, ' ')}\n\n${prompt}`
      : prompt;
    if (streaming && !steer && sid) {
      if (paused) { setNotice('Edit or remove paused messages before queuing another.'); return; }
      const inputId = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function' ? `in_${crypto.randomUUID()}` : `in_${Date.now()}`;
      if (!awaiting.current) {
        awaiting.current = state.pending?.requestId || '__pending__';
        queuedAfterRowId.current = last?.id ?? null;
      }
      enqueue((q) => [...q, { sid, prompt: outboundPrompt, images, inputId }]);
      onClearReplyTo?.();
      clear();
      return;
    }
    setSending(true);
    try {
      if (steer && sid && api) {
        await api.steer(sid, outboundPrompt);
        setNotice('Sent guidance to the active reply.');
        onClearReplyTo?.();
        clear();
      } else if (!streaming && (await onSend(outboundPrompt, images)) !== false) {
        onClearReplyTo?.();
        clear();
      }
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'Could not send.');
    } finally {
      setSending(false);
    }
  }

  const trailingSlashMatch = !offline && !slashDismissed ? text.match(/(?:^|\s)\/([a-z0-9_-]*)$/i) : null;
  const slashQuery = trailingSlashMatch ? (trailingSlashMatch[1] ?? '').toLowerCase() : null;
  const slashIsStandalone = trailingSlashMatch !== null && /^\/[a-z0-9_-]*$/i.test(text.trim());
  const baseSlashCommands: ReadonlyArray<SlashMenuItem> = commands.length > 0
    ? commands.map((c) => {
        const takesArgs = c.takesArgs ?? (c.usage.includes('<') || c.usage.includes('['));
        return {
          token: takesArgs ? `/${c.name} ` : `/${c.name}`,
          label: `/${c.name}`,
          hint: c.summary || c.usage,
          immediate: !takesArgs && c.kind !== 'workflow' && c.kind !== 'skill',
        };
      })
    : SLASH_COMMANDS;
  const seenSlashNames = new Set(baseSlashCommands.map((c) => c.label.slice(1).toLowerCase()));
  const allSlashItems: SlashMenuItem[] = [
    ...baseSlashCommands,
    ...skills
      .filter((s) => s.name && !seenSlashNames.has(s.name.toLowerCase()))
      .map((s) => ({
        token: `/${s.name} `,
        label: `/${s.name}`,
        hint: s.description ? `Skill · ${s.description.slice(0, 72)}` : 'Skill · load procedure for this turn',
      })),
  ];
  const slashMatches = slashQuery !== null
    ? allSlashItems.filter((c) => !slashQuery || c.label.slice(1).toLowerCase().includes(slashQuery))
    : [];
  const activeSlashIdx = slashMatches.length ? Math.min(slashIdx, slashMatches.length - 1) : 0;

  useEffect(() => {
    setSlashIdx(0);
    if (!/(?:^|\s)\/[a-z0-9_-]*$/i.test(text)) setSlashDismissed(false);
  }, [text]);

  async function pickSlashCommand(c: SlashMenuItem) {
    if (c.immediate && !docs.length && slashIsStandalone && !streaming && !lock) {
      setSending(true);
      try {
        if ((await onSend(c.token, images)) !== false) clear();
      } catch (e) {
        setNotice(e instanceof Error ? e.message : 'Could not send.');
      } finally {
        setSending(false);
      }
      return;
    }
    const insertToken = c.token.endsWith(' ') ? c.token : c.token + ' ';
    setText((prev) => prev.replace(/(?:^|\s)\/[a-z0-9_-]*$/i, (m) => (m.startsWith(' ') || m.startsWith('\n') || m.startsWith('\t') ? m[0] : '') + insertToken));
    setSlashDismissed(true);
    textarea.current?.focus();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (slashMatches.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSlashIdx((i) => (i + 1) % slashMatches.length);
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSlashIdx((i) => (i - 1 + slashMatches.length) % slashMatches.length);
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setSlashDismissed(true);
        return;
      }
      if (e.key === 'Tab') {
        e.preventDefault();
        const picked = slashMatches[activeSlashIdx];
        if (picked) void pickSlashCommand(picked);
        return;
      }
      if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
        const picked = slashMatches[activeSlashIdx];
        const exactStandalone = slashIsStandalone && picked && text.trim().toLowerCase() === picked.label.toLowerCase();
        if (picked && (!exactStandalone || !picked.immediate)) {
          e.preventDefault();
          void pickSlashCommand(picked);
          return;
        }
      }
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      if (holdSend) { setNotice('Chat is still opening. Your draft is kept.'); return; }
      void submit();
    }
  }

  useEffect(() => {
    if (effortSave?.state === 'saved' && savedEffort === effortSave.chosen) setEffortSave(null);
  }, [savedEffort, effortSave]);

  const chooseEffort = async (chosen: Effort) => {
    close();
    if (!effortNeedsSave(savedEffort, effortSave, chosen)) return;
    if (!onSetEffort) { setEffortSave({ chosen, state: 'failed' }); return; }
    setEffortSave({ chosen, state: 'saving' });

    let ok: boolean;
    try {
      ok = (await onSetEffort(chosen)) !== false;
    } catch {
      ok = false;
    }
    if(session.current !== sid)return;
    if (!ok) setNotice('Could not change effort.');
    setEffortSave({ chosen, state: ok ? 'saved' : 'failed' });
  };

  const chooseFiles = (input: HTMLInputElement | null) => { close(); input?.click(); };
  const options = (id: string) => ({
    'aria-expanded': menu === id,
    'aria-haspopup': 'dialog' as const,
    onClick: (e: React.MouseEvent<HTMLButtonElement>) => toggle(id, e.currentTarget),
  });
  const recording = voice.phase.startsWith('Listening');

  return (
    <div
      className="nx-chat-composer nb"
      data-typing={text.length > 0 ? 'true' : undefined}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); if (!lock) void add(Array.from(e.dataTransfer.files)); }}
    >
      {menu && createPortal(
        <div ref={popup} className="nb-popup jg-glass-popover" role="dialog" aria-label={menu} data-kind={menu}>
          {menu === 'attach' && <>
            <small>ATTACH &amp; OPTIONS</small>
            {deviceActions() && <button onClick={() => {
              close();
              void addDeviceInput(text, value => setText(t => t ? t + '\n' + value : value), setNotice);
            }}><Smartphone />Device actions</button>}
            <button onClick={() => chooseFiles(file.current)}><FileText />Files and photos</button>
            <button onClick={() => { link(''); open('link'); }}><Link />Link</button>
            {!simple && <button onClick={() => chooseFiles(folder.current)}><FolderOpen />Folder…</button>}
            <hr />
            <button onClick={() => { void onOpenModels?.(); open('models'); }}>Model · {current}</button>
            {!!levels.length && <button onClick={() => open('effort')}>Effort · {effortLabel(shownEffort)}</button>}
            {onSetSessionMode && (
              <button onClick={() => open('mode')}>Mode · {(state.sessionMode || 'agent').toUpperCase()}</button>
            )}
            <button onClick={() => open('voice')}><Mic size={14} />Voice options</button>
            <hr />
            <small>Drop files or paste images. Text files are included in the message.</small>
          </>}
          {menu === 'link' && <form onSubmit={(e) => {
            e.preventDefault();
            const href = safeLink(url);
            if (href) { attach((a) => [...a, { name: 'Link', body: href }]); open(''); textarea.current?.focus(); }
          }}>
            <b>Attach link</b>
            <input aria-label="Link URL" placeholder="https://example.com/post" value={url} onChange={(e) => link(e.target.value)} maxLength={2048} />
            <div className="nb-search"><button type="button" onClick={close}>Cancel</button><button disabled={!safeLink(url)}>Attach</button></div>
          </form>}
          {menu === 'models' && <BarModels follow={onDefault} effort={shownEffort} state={state} close={close} refresh={onRefresh} pick={onPickModel} />}
          {menu === 'effort' && !!levels.length && <><small>Pin effort to this chat · {current}</small><div role="listbox" aria-label="Reasoning effort">{levels.map((e) => <button role="option" key={e} aria-selected={shownEffort === e} disabled={effortSave?.state === 'saving'} onClick={() => void chooseEffort(e)}>{effortLabel(e)}{shownEffort === e && <Check />}</button>)}</div></>}
          {menu === 'mode' && onSetSessionMode && (
            <>
              <small>SESSION MODE</small>
              <div role="listbox" aria-label="Session mode">
                {([
                  { id: 'agent', label: 'Agent · Full tools & edits' },
                  { id: 'plan', label: 'Plan · Read-only planning' },
                  { id: 'chat', label: 'Chat · Conversation only' },
                ] as const).map((m) => (
                  <button
                    key={m.id}
                    role="option"
                    aria-selected={(state.sessionMode || 'agent') === m.id}
                    onClick={() => { close(); void onSetSessionMode(m.id); }}
                  >
                    {m.label}
                    {(state.sessionMode || 'agent') === m.id && <Check />}
                  </button>
                ))}
              </div>
            </>
          )}
          {menu === 'voice' && <>
            <button role="switch" aria-checked={voice.mode === 'talk'} disabled={!!voice.mode && voice.mode !== 'talk'} onClick={() => { close(); if (voice.mode === 'talk') voice.stop(); else void voice.start('talk'); }}><i /><span>Talk mode (hands-free)<small>Full-duplex MLX voice with instant barge-in.</small></span></button>
            <button onClick={() => { close(); voice.mode === 'dictate' ? voice.finish() : void voice.start('dictate'); }}><Mic size={14} />{voice.mode === 'dictate' ? 'Finish dictation' : 'Dictate message'}</button>
            <button role="switch" aria-checked={voice.mode === 'wake'} disabled={!!voice.mode && voice.mode !== 'wake'} onClick={() => { if (voice.mode === 'wake') voice.stop(); else void voice.start('wake'); }}><i /><span>Wake word<small>Say “Hey Jaeger” and a message to draft it. Listens while this tab is visible.</small></span></button>
            <button role="switch" aria-checked={voice.read} onClick={() => voice.setRead(!voice.read)}><i />Read replies aloud</button>
            <hr /><button onClick={() => open('settings')}>Voice settings <span>›</span></button>
          </>}
          {menu === 'settings' && <><b>Voice settings</b><small>Input · Default microphone</small><label>Local speech voice<select value={voice.voice} onChange={(e) => voice.select(e.target.value)}><option value="">System voice (local)</option>{voice.voices.map((v) => <option key={v.voiceURI} value={v.voiceURI}>{v.name}</option>)}</select></label><small>Dictation uses Jaeger’s local gateway.</small><button onClick={close}>Done</button></>}
        </div>,
        document.body
      )}
      <input hidden type="file" multiple ref={file} onChange={(e) => { void add(Array.from(e.target.files ?? [])); e.target.value = ''; }} />
      <input hidden type="file" multiple ref={folder} {...{ webkitdirectory: '' }} onChange={(e) => { void add(Array.from(e.target.files ?? [])); e.target.value = ''; }} />

      {planBar}
      {queue.map((item, i) => (
        <div className="nb-strip" key={i}>
          <span>{paused ? 'Paused — edit to resend' : 'Queued'} · {item.prompt.slice(0, 60)}</span>
          <button disabled={!!prompt || draining} onClick={() => { setText(item.prompt); setImages(item.images); enqueue((q) => q.filter((_, j) => j !== i)); if (paused) pause(false); }}>Edit</button>
          <button disabled={draining} aria-label="Remove queued message" onClick={() => { enqueue((q) => q.filter((_, j) => j !== i)); if (paused) pause(false); }}>×</button>
        </div>
      ))}
      {voice.mode && (
        <div className="nb-strip">
          <span role="status">{voice.phase}</span>
          {recording && voice.mode !== 'wake' && <button onClick={voice.finish}>{voice.mode === 'talk' ? 'Send voice' : 'Insert text'}</button>}
          <button onClick={voice.stop}>End</button>
        </div>
      )}
      {streaming && prompt && (
        <div className="nb-strip">
          {!images.length && api && <button disabled={lock} onClick={() => void submit(true)}><CornerUpRight size={14} />{groupMembers.length > 0 ? 'Interrupt / Steer' : 'Steer'}</button>}
          <button disabled={lock} onClick={() => void submit()}><ListPlus size={14} />Queue message</button>
        </div>
      )}
      {replyTo && (
        <div className="nx-composer-reply-bar" role="status">
          <span>Replying to <strong>{replyTo.senderName}</strong></span>
          <span className="nx-composer-reply-excerpt">“{replyTo.excerpt}”</span>
          <button type="button" aria-label="Cancel reply" onClick={() => onClearReplyTo?.()}>
            <X size={13} />
          </button>
        </div>
      )}
      {(docs.length > 0 || images.length > 0 || (state.sessionMode && state.sessionMode !== 'agent')) && (
        <div className="nx-chat-chips">
          {state.sessionMode && state.sessionMode !== 'agent' && (
            <button
              type="button"
              className="nx-chat-chip"
              title="Session is in restricted mode — click to switch back to Agent mode"
              aria-label={`Exit ${state.sessionMode} mode and return to Agent mode`}
              onClick={() => { void onSetSessionMode?.('agent'); }}
            >
              <span>{state.sessionMode === 'plan' ? 'PLAN · Read-only' : 'CHAT · No tools'}</span>
              <X size={12} />
            </button>
          )}
          {docs.map((d, i) => <button key={i} className="nx-chat-chip" title={d.name === 'Link' ? d.body : d.name} onClick={() => attach((arr) => arr.filter((_, j) => i !== j))}>{d.name === 'Link' ? d.body : d.name}<X size={12} /></button>)}
          {images.map((src, i) => <button key={'img' + i} className="nx-chat-chip" aria-label="Remove image" onClick={() => setImages((arr) => arr.filter((_, j) => i !== j))}><img src={src} alt="" /><X size={12} /></button>)}
        </div>
      )}
      {slashMatches.length > 0 && (
        <div className="nx-mention-bar jg-glass-popover" role="listbox" aria-label="Slash commands">
          {slashMatches.map((c, idx) => (
            <button
              key={c.label}
              type="button"
              role="option"
              aria-selected={idx === activeSlashIdx}
              className="nx-mention-chip"
              title={c.hint}
              onMouseEnter={() => setSlashIdx(idx)}
              onClick={() => { void pickSlashCommand(c); }}
            >
              <strong>{c.label}</strong>
              <span>{c.hint}</span>
            </button>
          ))}
        </div>
      )}
      {/(?:^|\s)@[a-z0-9_-]*$/i.test(text) && !offline && (
        <div className="nx-mention-bar jg-glass-popover" role="listbox" aria-label="Context mentions">
          {[
            ...(groupMembers.length > 0
              ? [
                  { token: '@everyone ', label: '@everyone', hint: 'Address everyone in this group room' },
                  ...groupMembers.map((gm) => {
                    const handle = gm.name.toLowerCase().replace(/[^a-z0-9_-]+/g, '') || gm.id;
                    return { token: `@${handle} `, label: `@${handle}`, hint: `Address ${gm.name} directly` };
                  }),
                ]
              : []),
            ...CONTEXT_MENTIONS,
          ].filter((m) => {
            const match = text.match(/(?:^|\s)@([a-z0-9_-]*)$/i);
            const q = (match?.[1] ?? '').toLowerCase();
            return !q || m.label.slice(1).toLowerCase().startsWith(q);
          }).map((m) => (
            <button
              key={m.label}
              type="button"
              role="option"
              className="nx-mention-chip"
              title={m.hint}
              onClick={() => {
                setText((prev) => prev.replace(/(?:^|\s)@[a-z0-9_-]*$/i, (s) => (s.startsWith(' ') ? ' ' : '') + m.token));
                textarea.current?.focus();
              }}
            >
              <strong>{m.label}</strong>
              <span>{m.hint}</span>
            </button>
          ))}
        </div>
      )}

      <ComposerLens agentName={agentName} textarea={textarea} voice={!!voice.mode} streaming={streaming}
        leading={
          <button
            className="nx-chat-icon-button nx-chat-composer-add"
            aria-label="Add files or options"
            title="Add files or options"
            disabled={lock}
            {...options('attach')}
          >
            <Plus size={19} />
          </button>
        }
          value={text}
          readOnly={sending}
          disabled={offline}
          placeholder={offline ? 'Gateway offline' : streaming ? 'Queue or steer…' : `Ask ${agentName}…`}
          onChange={(e) => { setSlashDismissed(false); setText(e.target.value); recordCaret(e.target); }}
          onSelect={(e) => recordCaret(e.currentTarget)}
          onKeyUp={(e) => recordCaret(e.currentTarget)}
          onKeyDown={onKeyDown}
          onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); void add(Array.from(e.clipboardData.files)); } }}
      >
          <div className="nx-chat-model">
            <button
              className="nx-chat-model-pill"
              disabled={lock}
              title={active ? modelTitle(active) : current}
              aria-label="Switch model"
              {...options('models')}
              onClick={(e) => { if (menu !== 'models') void onOpenModels?.(); toggle('models', e.currentTarget); }}
            >
              <span className="nx-chat-model-pill-name">
                <span className="model-long">{current}</span><span className="model-short">{compactName}</span>
              </span>
            </button>
          </div>
          {!!levels.length && <button
            className="nx-chat-composer-effort"
            disabled={lock}
            aria-label={'Effort: ' + effortLabel(shownEffort)}
            title={effortTitle(effortSave)}
            {...options('effort')}
          >
            <span>{effortLabel(shownEffort)}</span>
            <ChevronDown size={13} aria-hidden="true" />
          </button>}
          <button
            className="nx-chat-composer-voice"
            disabled={lock}
            aria-label="Voice and dictation options"
            title="Voice and dictation options"
            {...options('voice')}
          >
            <Mic size={16} aria-hidden="true" />
            <ChevronDown size={12} aria-hidden="true" />
          </button>
          {streaming || awaitingApproval ? (
            <button
              className="nx-chat-send nx-chat-stop"
              aria-label="Stop the reply"
              title="Stop"
              onClick={() => { if (queue.length) pause(true); voice.stop(); onStop(); }}
            >
              <Square size={15} />
            </button>
          ) : prompt || offline ? (
            <SendButton disabled={lock || holdSend} onSend={() => void submit()} />
          ) : (
            <button
              className="nx-chat-send nx-chat-send-voice"
              disabled={lock}
              aria-label={voice.mode ? 'End voice' : `Talk to ${agentName}`}
              title={voice.mode ? 'End voice' : 'Voice'}
              onClick={() => (voice.mode ? voice.stop() : void voice.start('talk'))}
            >
              {voice.mode === 'dictate' ? <Mic size={17} /> : <AudioLines size={17} />}
            </button>
          )}
      </ComposerLens>
      {workspaceBar && <WorkspaceDock sid={state.sessionId}>{workspaceBar}</WorkspaceDock>}
      {(notice || reading) && <div role="status" className="nx-chat-notice">{reading ? 'Reading files…' : notice}</div>}
    </div>
  );
}

export function currentModel(models: ModelInfo[], routing: RoutingInfo | null): string {
  const id = routing?.primary ?? '';
  const exact = models.find((m) => m.id === id);
  if (exact) return exact.label;
  if (!id || id === 'auto') return models.length ? 'Auto' : 'Model';
  return id;
}
