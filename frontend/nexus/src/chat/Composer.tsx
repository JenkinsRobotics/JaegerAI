import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode, type RefObject } from 'react';
import { AudioLines, ChevronDown, Mic, Plus, ArrowUp, FileText, FolderOpen, Link, Check, ListPlus, CornerUpRight, Square, X } from 'lucide-react';
import { createPortal } from 'react-dom';
import type { Gateway } from '../gateway/index.ts';
import { BarModels } from './BarModels.tsx';
import { useBarVoice } from './BarVoice.tsx';
import { type Attachment, safeLink, withAttachments } from './bar.ts';
import './bar.css';
import type { ChatState } from './state.ts';
import type { ModelInfo, RoutingInfo } from '../gateway/index.ts';
import { EFFORTS, effortFromValue, effortLabel, effortNeedsSave, effortTitle, visibleEffort, type Effort, type EffortSave } from './composer-model.ts';
import { composerDraftStore } from './composer-store.ts';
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
  onSend: (text: string, images: string[]) => Promise<boolean> | void;
  onStop: () => void;
  onPickModel: (modelId: string) => Promise<boolean>;
  onOpenModels?: () => Promise<ModelInfo[]>;
  /**
   * Change the reasoning effort: the gateway's setRouting({ reasoning_effort }) and true when it took the value.
   * The component reads the current value from `state.routing` (getRouting()); without this prop a choice
   * cannot be saved and the control reports that it could not change the effort.
   */
  onSetEffort?: (effort: Effort) => Promise<boolean> | boolean | void;
  /** Optional pinned delegative plan/steering bar docked cleanly above the floating lens. */
  planBar?: ReactNode;
};

const MAX_IMAGES = 4;
const MAX_IMAGE_BYTES = 6 * 1024 * 1024;

/** Read an image file as a data URL. Resolves to null for anything too large or not a picture. */
export function fileToDataUrl(file: File, maxBytes = MAX_IMAGE_BYTES): Promise<string | null> {
  if (!file.type.startsWith('image/') || file.size > maxBytes) return Promise.resolve(null);
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null);
    reader.onerror = () => resolve(null);
    reader.readAsDataURL(file);
  });
}

const CONTEXT_MENTIONS: ReadonlyArray<{ token: string; label: string; hint: string }> = [
  { token: '@file:', label: '@file', hint: 'Reference a workspace file path' },
  { token: '@diff ', label: '@diff', hint: 'Include current workspace diff' },
  { token: '@symbol:', label: '@symbol', hint: 'Reference a function or class symbol' },
  { token: '@terminal ', label: '@terminal', hint: 'Reference recent terminal output' },
];

export function Composer({ agentName = 'Jaeger', state, simple, api, onDefault, onRefresh, disabled, focusRef, onSend, onStop, onPickModel, onOpenModels, onSetEffort, planBar }: ComposerProps) {
  const sid = state.sessionId;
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

  const file = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const owned = useRef<HTMLTextAreaElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const textarea = focusRef ?? owned;

  const streaming = !!state.pending;
  const offline = !!disabled;
  const current = currentModel(state.models, state.routing);
  const savedEffort = effortFromValue(state.routing?.reasoning_effort);
  const shownEffort = visibleEffort(savedEffort, effortSave);
  const prompt = withAttachments(text, docs) || (images.length ? 'Describe the attached images.' : '');
  const voice = useBarVoice(state, api, setNotice, (s) => { setText((t) => (t ? t + ' ' + s : s)); textarea.current?.focus(); }, (s) => onSend(s, []));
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

  const clear = () => { composerDraftStore.clearSent(sid); };
  const last = state.rows.at(-1);
  const draining = useRef(false);
  const awaiting = useRef<string | null>(null);
  const [paused, pause] = useState(false);

  useEffect(() => {
    if (!queue.length) { pause(false); awaiting.current = null; return; }
    if (state.pending?.requestId && !paused) awaiting.current = state.pending.requestId;
    if (!streaming && last?.kind === 'reply' && last.status !== 'complete') pause(true);
  }, [queue, state.pending, last, paused, streaming]);

  useEffect(() => {
    const item = queue[0];
    if (!item || paused || streaming || lock || item.sid !== sid || draining.current || last?.kind !== 'reply' || last.status !== 'complete') return;
    if (!awaiting.current || last.requestId !== awaiting.current) return;
    awaiting.current = null;
    draining.current = true;
    enqueue((q) => q.slice(1));
    Promise.resolve(onSend(item.prompt, item.images)).finally(() => { draining.current = false; });
  }, [last, queue, sid, streaming, lock, onSend, paused]);

  async function submit(steer = false) {
    if (!prompt || lock) return;
    if (streaming && !steer && sid) {
      if (paused) { setNotice('Edit or remove paused messages before queuing another.'); return; }
      enqueue((q) => [...q, { sid, prompt, images }]);
      clear();
      return;
    }
    setSending(true);
    try {
      if (steer && sid && api) {
        await api.steer(sid, prompt);
        setNotice('Sent guidance to the active reply.');
        clear();
      } else if (!streaming && (await onSend(prompt, images)) !== false) {
        clear();
      }
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'Could not send.');
    } finally {
      setSending(false);
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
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
    composerDraftStore.patch(sid, { effortOverride: chosen });
    let ok: boolean;
    try {
      ok = (await onSetEffort(chosen)) !== false;
    } catch {
      ok = false;
    }
    if (!ok) setNotice('Could not change effort.');
    setEffortSave({ chosen, state: ok ? 'saved' : 'failed' });
  };

  const handlePickModel = async (id: string) => {
    composerDraftStore.patch(sid, { modelOverride: id });
    return onPickModel(id);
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
            <button onClick={() => chooseFiles(file.current)}><FileText />Files and photos</button>
            <button onClick={() => { link(''); open('link'); }}><Link />Link</button>
            {!simple && <button onClick={() => chooseFiles(folder.current)}><FolderOpen />Folder…</button>}
            <hr />
            <button onClick={() => { void onOpenModels?.(); open('models'); }}>Model · {current}</button>
            <button onClick={() => open('effort')}>Effort · {effortLabel(shownEffort)}</button>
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
          {menu === 'models' && <BarModels api={api} follow={onDefault} effort={shownEffort} setEffort={onSetEffort} state={state} close={close} refresh={onRefresh} pick={handlePickModel} />}
          {menu === 'effort' && <><small>REASONING EFFORT</small><div role="listbox" aria-label="Reasoning effort">{EFFORTS.map((e) => <button role="option" key={e} aria-selected={shownEffort === e} disabled={effortSave?.state === 'saving'} onClick={() => void chooseEffort(e)}>{effortLabel(e)}{shownEffort === e && <Check />}</button>)}</div></>}
          {menu === 'voice' && <>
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

      {(docs.length > 0 || images.length > 0) && (
        <div className="nx-chat-chips">
          {docs.map((d, i) => <button key={i} className="nx-chat-chip" title={d.name === 'Link' ? d.body : d.name} onClick={() => attach((arr) => arr.filter((_, j) => i !== j))}>{d.name === 'Link' ? d.body : d.name}<X size={12} /></button>)}
          {images.map((src, i) => <button key={'img' + i} className="nx-chat-chip" aria-label="Remove image" onClick={() => setImages((arr) => arr.filter((_, j) => i !== j))}><img src={src} alt="" /><X size={12} /></button>)}
        </div>
      )}
      {queue.map((item, i) => (
        <div className="nb-strip" key={i}>
          <span>{paused ? 'Paused — edit to resend' : 'Queued'} · {item.prompt.slice(0, 60)}</span>
          <button disabled={!!prompt} onClick={() => { setText(item.prompt); setImages(item.images); enqueue((q) => q.filter((_, j) => j !== i)); }}>Edit</button>
          <button aria-label="Remove queued message" onClick={() => enqueue((q) => q.filter((_, j) => j !== i))}>×</button>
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
          {!images.length && api && <button disabled={lock} onClick={() => void submit(true)}><CornerUpRight size={14} />Steer</button>}
          <button disabled={lock} onClick={() => void submit()}><ListPlus size={14} />Queue message</button>
        </div>
      )}
      {planBar}
      {/(?:^|\s)@[a-z]*$/i.test(text) && !offline && (
        <div className="nx-mention-bar jg-glass-popover" role="listbox" aria-label="Context mentions">
          {CONTEXT_MENTIONS.filter((m) => {
            const match = text.match(/(?:^|\s)@([a-z]*)$/i);
            const q = (match?.[1] ?? '').toLowerCase();
            return !q || m.label.slice(1).startsWith(q);
          }).map((m) => (
            <button
              key={m.label}
              type="button"
              role="option"
              className="nx-mention-chip"
              title={m.hint}
              onClick={() => {
                setText((prev) => prev.replace(/(?:^|\s)@[a-z]*$/i, (s) => (s.startsWith(' ') ? ' ' : '') + m.token));
                textarea.current?.focus();
              }}
            >
              <strong>{m.label}</strong>
              <span>{m.hint}</span>
            </button>
          ))}
        </div>
      )}

      {/* Layer 1 Floating Liquid Glass Composer Lens */}
      <div
        className="nx-chat-composer-row composer-lens jg-glass-material jg-optical-lens"
        data-slot="composer-surface"
        data-voice={voice.mode ? 'true' : undefined}
        data-streaming={streaming ? 'true' : undefined}
      >
        <button
          className="nx-chat-icon-button nx-chat-composer-add"
          aria-label="Add files or options"
          title="Add files or options"
          disabled={lock}
          {...options('attach')}
        >
          <Plus size={19} />
        </button>
        <textarea
          ref={textarea}
          className="nx-chat-input"
          aria-label={`Message ${agentName}`}
          rows={1}
          value={text}
          readOnly={sending}
          disabled={offline}
          placeholder={offline ? 'Gateway offline' : streaming ? 'Queue or steer…' : `Ask ${agentName}…`}
          onChange={(e) => { setText(e.target.value); recordCaret(e.target); }}
          onSelect={(e) => recordCaret(e.currentTarget)}
          onKeyUp={(e) => recordCaret(e.currentTarget)}
          onKeyDown={onKeyDown}
          onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); void add(Array.from(e.clipboardData.files)); } }}
        />
        <div className="nx-chat-composer-controls">
          <div className="nx-chat-model">
            <button
              className="nx-chat-model-pill"
              disabled={lock}
              title={current}
              aria-label="Switch model"
              {...options('models')}
              onClick={(e) => { if (menu !== 'models') void onOpenModels?.(); toggle('models', e.currentTarget); }}
            >
              <span className="nx-chat-model-pill-name">
                {current}{state.models.find((m) => m.id === state.routing?.primary)?.options?.fast ? ' · Fast' : ''}
              </span>
            </button>
          </div>
          <button
            className="nx-chat-composer-effort"
            disabled={lock}
            aria-label={'Effort: ' + effortLabel(shownEffort)}
            title={effortTitle(effortSave)}
            {...options('effort')}
          >
            <span>{effortLabel(shownEffort)}</span>
            <ChevronDown size={13} aria-hidden="true" />
          </button>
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
          {streaming ? (
            <button
              className="nx-chat-send nx-chat-stop"
              aria-label="Stop the reply"
              title="Stop"
              onClick={() => { if (queue.length) pause(true); voice.stop(); onStop(); }}
            >
              <Square size={15} />
            </button>
          ) : prompt || offline ? (
            <button
              aria-label="Send"
              title="Send (Enter)"
              className="nx-chat-send"
              disabled={lock}
              onClick={() => void submit()}
            >
              <ArrowUp size={18} />
            </button>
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
        </div>
      </div>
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

