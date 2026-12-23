import NavAgents from './destinations/agents';
import NavConnections from './destinations/connections';
import NavLibrary from './destinations/library';
import NavRoutines from './destinations/routines';
import NavInbox from './destinations/inbox';
import NavMarket from './destinations/market';
import NavAccount from './destinations/account';
import NavNotifications from './destinations/notifications';
import './destinations/frame.css';
import { FooterIcon as NavGlyph } from './status/FooterIcon.tsx';
import {useMarketTabs} from './app-shell/useMarketTabs.ts';
import { RemoteMachinesSection } from './app-shell/RemoteMachinesSection.tsx';
import { Activity, BookOpen, Bot, Brain, Briefcase, Building2, Clapperboard, Cpu, Ellipsis, Laptop, Menu, MessageSquare, Mic, MicOff, PhoneOff, Plug, Radio, Rss, ScrollText, Server, SlidersHorizontal, Sparkles, Users, Video, VolumeX, Workflow, Wrench, Cable, Clock, Inbox as InboxIcon, File, Link2 }
from 'lucide-react';
import { LayoutEditor } from './layout-editor/LayoutEditor.tsx';
import { LayoutZones, EventLog } from './layout-editor/LayoutZones.tsx';
import { emptyLayout, loadLayout, removePane, saveLayout, type Layout } from './layout-editor/layout.ts';
// Jaeger AI's NexusUI screen, copied from Omni's, in the NexusUI app shell (app-shell/: Aether Studio's sidebar, no header).
// Chat: the avatar (the face it wears: Jaeger Avatar's flat face in Jaeger's own frozen look, or a pack's VRM such as
// Vita, speaking with Jaeger Agent's Kokoro voice) beside the chat, which runs on the Gateway. The other pages are the Swift app's native surfaces (INVENTORY.md).
// `#pill` is Quick Ask.
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
const LazyWorldviewPane = lazy(() => import('./worldview/WorldviewPane.tsx').then((m) => ({ default: m.WorldviewPane })));
import { createRoot } from 'react-dom/client';
import './jaeger-tokens-bridge.css';
import './app.css';
import './layout/jaeger-layout.css';
import './layout/round1.css';
import './layout/round2.css';
import { health, hear, interrupt, listen, loadConfig, loadOlderHistory, newTopic, pending, say, sayWithImages, speakAloud, wear, type CameraStateEvent, type Config, type Health, type VisionObservation } from './agent.ts';
import { attach } from './attach.ts';
import { recordClip } from './mic.ts';
import { empty, onEvent, prependHistory, sent, type AgentEvent, type Chat as ChatState } from './chat.ts';
import { useRunState } from './RunControls';
import { ChatModule } from './chat/index.tsx';
import { createGateway } from './gateway/index.ts';
import { useStatusBar } from './status/useStatusBar.ts';
import type {Target} from './status/FooterMenu.tsx';
import { StatusBar } from './status/StatusBar.tsx';
import { LiveChatDock } from './LiveChatDock.tsx';
import { useSettingsAppearance } from './settings/preferences';
import { SettingsHome } from './settings/SettingsHome';
import { Settings, Shell } from './Shell.tsx';
import { Work } from './Work.tsx';
import { Logs } from './Logs.tsx';
import { LiveOffice } from './LiveOffice.tsx';
import { Stage } from './Stage.tsx';
import type { AvatarAffectEvent } from './avatarDriver.ts';
import type { PillBotHudKind, PillBotHudOverlay } from './face/pillbot.ts';
import { moodFor } from './mood.ts';
import { voice } from './voice.ts';
import { createSentenceStreamer, startVoiceConversation, type VoiceConversationHandle, type VoicePhase } from './voiceConversation.ts';
import { BesideChat, BrowserPane, type BrowserTarget } from './BrowserPane.tsx';
import { AppShell, type ShellSection } from './app-shell/AppShell.tsx';
import './chat-focus.css';
import { AgentOverviewPane, Routines } from './chat/AgentPanel.tsx';
import './layout/workspace.css';
import './layout/mobile-unified.css';

// The one gateway client: every module talks to the backend through this.
const gateway = createGateway();

const speaker = voice();   // her voice: each reply's sound, played here; the face's mouth follows its loudness
type Seen = { at: string; kind: string; text: string };
const PILL = location.hash === '#pill';
type Destination = { id: string; label: string; icon: React.ReactNode; path?: string };
// Stock Jaeger mirrors Hermes Agent's exact 7 core tabs.
// All Jaeger-specific features (Live Office, Work, Studio, Machine, Research, Logs, Feed)
// are modular add-ons toggled in Jaeger Market and rendered below the sidebar divider.
const SECTIONS: (Omit<ShellSection, 'items'> & { items: Destination[] })[] = [
  { id: 'primary', items: [
    { id: 'chat', label: 'Chats', icon: <NavGlyph name="message" /> },
    { id: 'agents', label: 'Agents', icon: <NavGlyph name="robot" /> },
    { id: 'connections', label: 'Connections', icon: <NavGlyph name="circle-square" /> },
    { id: 'market', label: 'Jaeger Market', icon: <NavGlyph name="plug" /> },
    { id: 'library', label: 'Library', icon: <NavGlyph name="file" /> },
    { id: 'routines', label: 'Routines', icon: <NavGlyph name="clock" /> },
    { id: 'inbox', label: 'Inbox', icon: <NavGlyph name="inbox" /> },
  ] },
];
const sidebarViews={agents:NavAgents,connections:NavConnections,library:NavLibrary,routines:NavRoutines,inbox:NavInbox};
const MARKET_ITEMS: Destination[] = [
  { id: 'office', label: 'Live Office', icon: <Building2 strokeWidth={1.8} /> },
  { id: 'work', label: 'Work', icon: <Briefcase size={16} strokeWidth={1.75} /> },
  { id: 'studio', label: 'Studio', icon: <Clapperboard size={16} strokeWidth={1.75} /> },
  { id: 'machine', label: 'Machine', icon: <Laptop size={16} strokeWidth={1.75} /> },
  { id: 'research', label: 'Research', icon: <BookOpen size={16} strokeWidth={1.75} /> },
  { id: 'logs', label: 'Logs', icon: <ScrollText strokeWidth={1.8} /> },
  { id: 'feed', label: 'Feed', icon: <Rss strokeWidth={1.8} />, path: '/feed' },
  { id: 'creator', label: 'Creator', icon: <Clapperboard strokeWidth={1.8} />, path: '/creator' },
];
const OFFICE_TABS: Destination[] = [
  { id: 'office', label: 'Live Office', icon: <Building2 size={14} strokeWidth={1.8} /> },
  { id: 'work', label: 'Work & Queue', icon: <Workflow size={14} strokeWidth={1.8} /> },
  { id: 'characters', label: 'Characters & Team', icon: <Users size={14} strokeWidth={1.8} />, path: '/characters' },
];
const MAC_TABS: Destination[] = [
  { id: 'monitor', label: 'Monitor & Controls', icon: <Activity size={14} strokeWidth={1.8} /> },
  { id: 'droid', label: 'Droid', icon: <Bot size={14} strokeWidth={1.8} /> },
  { id: 'stack', label: 'Activity & Stack', icon: <Server size={14} strokeWidth={1.8} /> },
];
const SETTINGS_TABS: Destination[] = [
  { id: 'workspace', label: 'General', icon: <SlidersHorizontal size={14} strokeWidth={1.8} /> },
  { id: 'mac', label: 'Mac App', icon: <Laptop size={14} strokeWidth={1.8} /> },
  { id: 'models', label: 'Models', icon: <Cpu size={14} strokeWidth={1.8} /> },
  { id: 'integrations', label: 'Integrations', icon: <Plug size={14} strokeWidth={1.8} /> },
  { id: 'memory', label: 'Memory', icon: <Brain size={14} strokeWidth={1.8} /> },
  { id: 'tools', label: 'Tools', icon: <Wrench size={14} strokeWidth={1.8} /> },
  { id: 'skills', label: 'Skills', icon: <Sparkles size={14} strokeWidth={1.8} /> },
];
const destinations: Destination[] = SECTIONS.flatMap(section => section.items);
type TopicBoundary = {session: string; afterId: number; key: number; live?: {index: number; revision: number}};

function useAgent() {
  const [chat, setChat] = useState<ChatState>(empty);
  const [stopNotice, setStopNotice] = useState('');
  const stopVersion = useRef(0);
  const clearStop = () => { stopVersion.current++; setStopNotice(''); };
  const [seen, setSeen] = useState<Seen[]>([]);
  const [mic, setMic] = useState(false);
  const [pendingPics, setPendingPics] = useState<string[]>([]);
  const [mood, setMood] = useState('neutral');
  const [avatarAction, setAvatarAction] = useState<{ id: number; move?: string; gesture?: string; emotion?: string; clip?: string } | null>(null);
  const [avatarAffect, setAvatarAffect] = useState<AvatarAffectEvent | null>(null);
  const [avatarHud, setAvatarHud] = useState<PillBotHudOverlay | null>(null);
  const [cameraState, setCameraState] = useState<CameraStateEvent | null>(null);
  const [visionObs, setVisionObs] = useState<VisionObservation | null>(null);
  const [liveVoice, setLiveVoice] = useState(false);
  const liveVoiceRef = useRef(false);
  liveVoiceRef.current = liveVoice;
  const [voicePhase, setVoicePhase] = useState<VoicePhase>('off');
  const [voiceMuted, setVoiceMuted] = useState(false);
  const [voiceLevel, setVoiceLevel] = useState(0);
  const [voiceError, setVoiceError] = useState('');
  const voiceHandleRef = useRef<VoiceConversationHandle | null>(null);
  const ttsSpeakingRef = useRef(false);
  const toolsRunningRef = useRef(false);
  const sentenceStreamerRef = useRef(createSentenceStreamer({
    synthesize: text => speakAloud(text),
    playPcm: (pcm, rate) => {
      speaker.play(pcm, rate);
      setVoicePhase('speaking');
      void speaker.idle().then(() => {
        if (!ttsSpeakingRef.current && !speaker.playing()) {
          setMood('neutral');
          if (liveVoiceRef.current) setVoicePhase(chatRef.current.busy ? 'thinking' : 'listening');
        }
      });
    },
    onSpeakingChange: active => {
      ttsSpeakingRef.current = active;
      if (active) setVoicePhase('speaking');
      else if (liveVoiceRef.current && !speaker.playing()) setVoicePhase(chatRef.current.busy ? 'thinking' : 'listening');
    },
  }));
  const [loadingOlder, setLoadingOlder] = useState(false);
  const loadingOlderRef = useRef(false);
  const chatRef = useRef(chat);
  chatRef.current = chat;
  const [switchedCharacter, setSwitchedCharacter] = useState<string | null>(null);
  const [browserCommand, setBrowserCommand] = useState<{ id: number; url: string } | null>(null);
  const actionSeq = useRef(0);
  const [historyReady, setHistoryReady] = useState(false);
  const [historyRevision, setHistoryRevision] = useState(0);
  const stopMic = useRef<(() => Promise<string>) | null>(null);
  useEffect(() => listen((e: AgentEvent & { pcm?: string; rate?: number; move?: string; gesture?: string; emotion?: string; clip?: string; characterId?: string; url?: string; kind?: string; title?: string; value?: string; unit?: string; detail?: string; durationMs?: number; accent?: [number, number, number]; action?: string; awake?: boolean | null; sleeping?: boolean; camera?: string; estopLatched?: boolean; tracking?: boolean; scanning?: boolean; liveVision?: boolean; pose?: Record<string, unknown>; label?: string; frameId?: number; question?: string; ts?: number } & Partial<AvatarAffectEvent>) => {
    if (['user', 'done', 'reset'].includes(e.event ?? '')) clearStop();
    setChat(c => onEvent(c, e));
    if (e.event === 'history') {
      setHistoryReady(true);
      setHistoryRevision(revision => revision + 1);
      setMood('neutral');
    }
    if (e.event === 'avatar') {
      const nextId = ++actionSeq.current;
      setAvatarAction({ id: nextId, move: e.move, gesture: e.gesture, emotion: e.emotion, clip: e.clip });
      if (e.emotion) setMood(e.emotion);
    }
    if (e.event === 'avatar_hud' && e.value) {
      const nextId = ++actionSeq.current;
      const rawKind = String(e.kind || 'status');
      const kind: PillBotHudKind =
        rawKind === 'clock' || rawKind === 'metric' || rawKind === 'timer' || rawKind === 'checkpoint'
          ? rawKind : 'status';
      setAvatarHud({
        id: nextId,
        kind,
        title: e.title || '',
        value: String(e.value),
        unit: e.unit || '',
        detail: e.detail || '',
        accent: Array.isArray(e.accent) && e.accent.length >= 3 ? e.accent : undefined,
        startedAt: performance.now(),
        durationMs: Math.max(1500, Math.min(15000, Number(e.durationMs || 5200))),
      });
    }
    if (e.event === 'affect') {
      const nextId = ++actionSeq.current;
      setAvatarAffect({
        id: nextId,
        valence: e.valence,
        arousal: e.arousal,
        certainty: e.certainty,
        objective: e.objective,
        emotion: e.emotion,
        eyebrow_flash: e.eyebrow_flash,
        micro_expression: e.micro_expression,
        head_tilt: e.head_tilt,
        nod: e.nod,
        eye_contact_lock: e.eye_contact_lock,
      });
    }
    if (e.event === 'camera_state') {
      setCameraState({
        action: e.action,
        awake: e.awake,
        sleeping: e.sleeping,
        camera: e.camera,
        estopLatched: e.estopLatched,
        tracking: e.tracking,
        scanning: e.scanning,
        liveVision: e.liveVision,
        pose: e.pose as CameraStateEvent['pose'],
        ts: e.ts ?? Date.now() / 1000,
      });
    }
    if (e.event === 'vision_obs' && e.label) {
      setVisionObs({
        label: e.label,
        frameId: e.frameId,
        question: e.question,
        ts: e.ts ?? Date.now() / 1000,
      });
    }
    if (e.event === 'user') {
      toolsRunningRef.current = false;
      sentenceStreamerRef.current.reset();
      if (liveVoiceRef.current) setVoicePhase('thinking');
    }
    if (e.event === 'tool') {
      const running = !e.phase || e.phase === 'running';
      toolsRunningRef.current = running;
      // Clear any pre-tool narration from the speech buffer so only the final spoken answer is voiced
      if (running) sentenceStreamerRef.current.reset();
    }
    if (e.event === 'delta' && e.text && liveVoiceRef.current && !toolsRunningRef.current) {
      sentenceStreamerRef.current.pushDelta(e.text);
    }
    if (e.event === 'assistant' && e.text && liveVoiceRef.current) {
      toolsRunningRef.current = false;
      sentenceStreamerRef.current.flush(e.text);
    }
    if (e.event === 'done' && liveVoiceRef.current) {
      toolsRunningRef.current = false;
      if (!ttsSpeakingRef.current && !speaker.playing()) setVoicePhase('listening');
    }
    if (e.event === 'character' && e.characterId) {
      setSwitchedCharacter(e.characterId);
    }
    if (e.event === 'browser' && e.url) {
      const nextId = ++actionSeq.current;
      setBrowserCommand({ id: nextId, url: e.url });
    }
    const m = moodFor({ ...e, text: e.text?.toLowerCase() }, 'neutral');
    if (m) setMood(m);
    if (e.event === 'voice' && e.pcm && e.rate) {   // her reply, spoken: the mouth moves while it plays, then she rests
      speaker.play(e.pcm, e.rate);
      if (/\[(laugh|giggle)/i.test(e.text ?? '')) setMood('laughing');   // Kokoro plays a recorded laugh for these
      void speaker.idle().then(() => setMood('neutral'));
    }
    if (e.event && !['history', 'thinking', 'delta', 'assistant', 'user', 'reset', 'voice', 'affect'].includes(e.event))
      setSeen(s => (s[0]?.kind === e.event && s[0]?.text === (e.text ?? '') ? s   // one line per stretch of thinking, not per token
        : [{ at: new Date().toLocaleTimeString(), kind: e.event!, text: e.text ?? '' }, ...s].slice(0, 80)));
  }), []);
  const note = (text: string) => setChat(c => onEvent(onEvent(c, { event: 'status', text: `error: ${text}` }), { event: 'done' }));
  const send = (text: string, pics?: string[]) => {
    clearStop();
    const all = pics?.length ? pics : pendingPics;
    const outgoing = text.trim() || (all.length ? 'Please inspect the attached image(s).' : '');
    if (!chat.busy) setChat(c => sent(c, outgoing, all.length ? all : undefined));

    return (all.length ? sayWithImages(outgoing, all) : say(outgoing)).then(result => {
      if (all.length) setPendingPics(current => current.filter(pic => !all.includes(pic)));
      return result;
    }).catch(e => {
      if (chat.busy) setStopNotice(e.message); else note(e.message);
      throw e;
    });
  };
  const heard = (pcm: string) => {
    setChat(c => ({ ...c, busy: true, status: 'Hearing you' }));
    if (liveVoiceRef.current) setVoicePhase('thinking');
    hear(pcm).then(
      t => {
        if (!t) {
          if (liveVoiceRef.current) {
            setChat(c => ({ ...c, busy: false, status: 'Ready' }));
            setVoicePhase('listening');
          } else {
            note('nothing was heard');
          }
        }
      },
      e => {
        note(e.message);
        if (liveVoiceRef.current) setVoicePhase('listening');
      },
    );
  };

  // Hands-free real-time voice conversation lifecycle (adaptive VAD + full-duplex barge-in)
  useEffect(() => {
    if (!liveVoice) {
      sentenceStreamerRef.current.reset();
      speaker.stop();
      setVoicePhase('off');
      setVoiceLevel(0);
      setVoiceMuted(false);
      setVoiceError('');
      const handle = voiceHandleRef.current;
      voiceHandleRef.current = null;
      if (handle) void handle.stop();
      return;
    }
    let cancelled = false;
    setVoiceError('');
    setVoicePhase('listening');
    void startVoiceConversation({
      isSpeaking: () => speaker.playing() || ttsSpeakingRef.current,
      isBusy: () => chatRef.current.busy,
      onUtterance: pcm => {
        if (!cancelled && liveVoiceRef.current) heard(pcm);
      },
      onBargeIn: () => {
        sentenceStreamerRef.current.reset();
        speaker.stop();
        setMood('listening');
        if (chatRef.current.busy) void interrupt().catch(() => {});
      },
      onVadState: st => {
        if (cancelled) return;
        if (st === 'hearing') {
          setVoicePhase('hearing');
          setMood('listening');
        } else if (!speaker.playing() && !ttsSpeakingRef.current) {
          setVoicePhase(chatRef.current.busy ? 'thinking' : 'listening');
        }
      },
      onLevel: lvl => { if (!cancelled) setVoiceLevel(lvl); },
    }).then(handle => {
      if (cancelled) {
        void handle.stop();
        return;
      }
      voiceHandleRef.current = handle;
    }).catch(err => {
      if (cancelled) return;
      setVoiceError(`Microphone unavailable: ${(err as Error).message}`);
      setLiveVoice(false);
    });
    return () => {
      cancelled = true;
      const handle = voiceHandleRef.current;
      voiceHandleRef.current = null;
      if (handle) void handle.stop();
    };
  }, [liveVoice]);

  const toggleVoiceMute = () => {
    setVoiceMuted(prev => {
      const next = !prev;
      voiceHandleRef.current?.setMuted(next);
      return next;
    });
  };

  const interruptVoice = () => {
    sentenceStreamerRef.current.reset();
    speaker.stop();
    setMood('neutral');
    if (chatRef.current.busy) void interrupt().catch(() => {});
    if (liveVoiceRef.current) setVoicePhase('listening');
  };
  const loadOlder = async (): Promise<boolean> => {
    if (loadingOlderRef.current) return false;
    const cur = chatRef.current;
    if (!cur.hasOlder) return false;
    const firstWithId = cur.messages.find(m => typeof m.id === 'number');
    if (!firstWithId?.id) return false;
    loadingOlderRef.current = true;
    setLoadingOlder(true);
    try {
      const page = await loadOlderHistory(firstWithId.id);
      if (page.ok && Array.isArray(page.messages)) {
        setChat(c => prependHistory(c, page.messages, Boolean(page.hasOlder)));
        return page.messages.length > 0;
      }
      return false;
    } catch {
      return false;
    } finally {
      loadingOlderRef.current = false;
      setLoadingOlder(false);
    }
  };
  return {
    chat, seen, mic, mood, avatarAction, avatarAffect, avatarHud, cameraState, visionObs, liveVoice, setLiveVoice, voicePhase, voiceMuted, voiceLevel, voiceError, toggleVoiceMute, interruptVoice, loadingOlder, loadOlder, switchedCharacter, browserCommand, send, historyReady, historyRevision, pendingPics, dropPic: (i: number) => setPendingPics(p => p.filter((_, k) => k !== i)),
    stopNotice,
    stop: async () => {
      speaker.stop();
      setMood('neutral');
      const version = ++stopVersion.current;
      setStopNotice('Requesting stop…');
      try {
        const result = await interrupt();
        if (version === stopVersion.current)
          {
            setStopNotice(result.cancelled ? 'Stopping at the next safe point…' : 'No active run at the Gateway');
            if (!result.cancelled) setChat(c => onEvent(c, {event: 'done'}));
          }
      } catch (error) {
        if (version === stopVersion.current) setStopNotice(`Could not stop: ${(error as Error).message}`);
      }
    },
    file: async (f: File) => {
      let got: Awaited<ReturnType<typeof attach>>;
      try {
        got = await attach(f);
      } catch (err) {
        note(`${f.name || 'photo'}: ${(err as Error).message || 'could not process attachment'}`);
        return;
      }
      const clip = got.find(a => a.kind === 'sound');
      if (clip) { heard(clip.data); return; }
      const pics = got.filter(a => a.kind === 'picture').map(a => a.data);
      if (pics.length) {
        // pictures join the composer as pending attachments (thumbnails), sent with the next message
        setPendingPics(p => [...p, ...pics].slice(0, 6));
        return;
      }
      note(`${f.name}: the Gateway takes text, text files, pictures, video keyframes and sound clips`);
    },
    toggleMic: async () => {
      if (stopMic.current) { const done = stopMic.current; stopMic.current = null; setMic(false); return heard(await done()); }
      // VoiceLLM-style instant barge-in: tapping mic while the assistant is speaking
      // interrupts TTS immediately and lets speaker output settle 120ms before capture.
      if (speaker.playing()) {
        speaker.stop();
        setMood('neutral');
        await new Promise(resolve => setTimeout(resolve, 120));
      }
      try { stopMic.current = await recordClip(); setMic(true); } catch (err) { note(`no microphone (${(err as Error).message})`); }
    },
  };
}

function applyAppearance() {
  const get = (key: string) => localStorage.getItem('jaeger.webui.' + key) || '';
  const root = document.documentElement;
  const mode = get('mode') || 'System';
  const isLight = mode === 'Light' || (mode === 'System' && matchMedia('(prefers-color-scheme: light)').matches);
  root.dataset.light = String(isLight);
  root.dataset.theme = isLight ? 'light' : 'dark';
  const accents: Record<string,string> = {White: '#dedee4', Blue: '#3589ff', Green: '#25855e'};
  root.style.setProperty('--aether-color-accent', accents[get('accent')] || '');
  const hexLum = (h: string) => {
    const raw = h.trim().replace(/^#/, '');
    const full = raw.length === 3 ? raw.split('').map(c => c + c).join('') : raw;
    if (!/^[0-9a-fA-F]{6}$/.test(full)) return null;
    const [r, g, b] = [0, 2, 4].map(i => { const s = parseInt(full.slice(i, i + 2), 16) / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  let bg = get('background').trim(), fg = get('foreground').trim();
  if (bg || fg) {
    const l1 = hexLum(bg || (isLight ? '#e9edf3' : '#111722')), l2 = hexLum(fg || (isLight ? '#17202d' : '#f1f5fa'));
    if (l1 !== null && l2 !== null && ((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)) < 4.5) {
      bg = ''; fg = '';
    }
  }
  root.style.setProperty('--aether-color-bg-app', bg);
  root.style.setProperty('--aether-color-text', fg);
  root.style.setProperty('--aether-font-family', ({Serif:'ui-serif, serif',Monospace:'ui-monospace, monospace'} as Record<string,string>)[get('font')] || '');
}

function App() {
  useEffect(() => {
    const scheme = matchMedia('(prefers-color-scheme: light)');
    applyAppearance();
    scheme.addEventListener('change', applyAppearance);
    window.addEventListener('storage', applyAppearance);
    return () => { scheme.removeEventListener('change', applyAppearance); window.removeEventListener('storage', applyAppearance); };
  }, []);
  const [cfg, setCfg] = useState<Config | null>(null);
  const [h, setH] = useState<Health | null>(null);
  const bar = useStatusBar(gateway);
  const marketTabs=useMarketTabs(gateway.sidebarTabs);
  const [page, setPage] = useState(location.hash==='#/settings'?'settings':'chat');
  const [chatRequest,requestChat]=useState<{sid?:string}>();
  useEffect(()=>{if(page!=='chat')requestChat(undefined);},[page]);
  const [chatToggle,toggleChats]=useState(0);
  const [navInfo,setNavInfo]=useState<{inbox?:number;routineAlert?:boolean}>({});
  useEffect(()=>{
    let live=true;
    const refresh=()=>gateway.navigation?.status().then(info=>{if(live)setNavInfo(info);}).catch(()=>{});
    refresh();const timer=setInterval(refresh,60000);return()=>{live=false;clearInterval(timer);};
  },[]);
  const navigation=SECTIONS.map(section=>({...section,items:section.items.map(item=>({...item,
    badge:item.id==='inbox'?navInfo.inbox:undefined, alert:item.id==='routines'&&navInfo.routineAlert}))}));
  const [avatarPosition, setAvatarPosition] = useState(() => {
    const saved = localStorage.getItem('nexus.avatar.position');
    // Chat gets the full width by default, as in Hermes; the avatar stage is an option in the top bar.
    return saved === 'above' || saved === 'beside' || saved === 'hidden' ? saved : 'hidden';
  });
  const [officeTab, setOfficeTab] = useState('office');
  const [workTab, setWorkTab] = useState<'queue' | 'routines' | 'inbox' | 'office'>('queue');
  const [researchTab, setResearchTab] = useState<'library' | 'feed'>('library');
  const [compactMenuOpen, setCompactMenuOpen] = useState(false);
  const [macTab, setMacTab] = useState('monitor');
  useSettingsAppearance(gateway);
  const [settingsRequest,showSettings]=useState({tab:''});
  const previous=useRef('chat');
  useEffect(()=>{if(page!=='settings')previous.current=page},[page]);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [footerTarget,openFooter]=useState<Target|null>(null);
  const [tourRequest,tour]=useState(0);
  useEffect(()=>{if(page!=='chat')tour(0);},[page]);
  const [reveal,revealPath]=useState<{path:string}>();
  const [layoutSession,setLayoutSession] = useState<string|null>(null);
  useEffect(()=>{openFooter(null);revealPath(undefined);},[layoutSession]);
  const [layoutsOpen, setLayoutsOpen] = useState(false);
  const [layout, setLayoutState] = useState<Layout>(() => loadLayout(window.localStorage));
  const setLayout = (next: Layout) => { setLayoutState(next); saveLayout(next, window.localStorage); };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.code === 'Backslash' || e.key === '\\' || e.key === '|')) { e.preventDefault(); setLayoutsOpen((open) => !open); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  const [liveDockOpen, setLiveDockOpen] = useState(false);
  const [browserTarget, setBrowserTarget] = useState<BrowserTarget | null>(null);
  const [reference, setReference] = useState<BrowserTarget | null>(null);
  const [chatJump, setChatJump] = useState<{messageId: number; request: number} | null>(null);
  const [coachingDraft, setCoachingDraft] = useState<string | null>(null);
  const request = useRef(0);
  const openBeside = (url: string) => { setBrowserTarget({url, request:++request.current}); setBrowserOpen(true); };
  const [worn, setWorn] = useState('');
  const [charChoices, setCharChoices] = useState<Array<{ id: string; name: string; kind: 'flat' | 'vrm' | 'image'; model?: string; card?: string }>>([]);
  const [sysSummary, setSysSummary] = useState<{ cpu: number; gpu: number; ram: number; swap: number; pressure: string; vrmFps: number } | null>(null);
  const a = useAgent();
  const run = useRunState(h?.session);
  const session = h?.session;
  const [topic, setTopic] = useState<TopicBoundary | null>(null);
  const [topicPending, setTopicPending] = useState(false);
  const [topicError, setTopicError] = useState('');
  const changingTopic = useRef(false);
  // A topic boundary is a transient view created only by an explicit click on
  // New topic. Persisting it made a reload/reconnect (especially through the
  // Tailscale browser route) reopen the new-topic view without another click.
  useEffect(() => { setTopic(null); }, [session]);

  async function startTopic() {
    if (!session || changingTopic.current || a.chat.busy || a.mic || run.active || run.queue.length) return;
    changingTopic.current = true;
    setTopicPending(true);
    setTopicError('');
    const index = a.chat.messages.length;
    const revision = a.historyRevision;
    try {
      const resetId = await newTopic(session);
      const afterId = a.chat.messages.reduce((latest, message) => Math.max(latest, message.id ?? 0), resetId);
      const key = Date.now();
      setTopic({session, afterId, key, live: {index, revision}});
    } catch (error) {
      setTopicError((error as Error).message);
    } finally {
      changingTopic.current = false;
      setTopicPending(false);
    }
  }
  useEffect(() => { loadConfig().then(c => { setCfg(c); setWorn(c.worn); document.title = PILL ? 'Ask Jaeger' : c.title; }); }, []);
  useEffect(() => {
    if (a.switchedCharacter) setWorn(a.switchedCharacter);
  }, [a.switchedCharacter]);
  useEffect(() => {
    if (a.browserCommand?.url) openBeside(a.browserCommand.url);
  }, [a.browserCommand]);
  useEffect(() => {
    if (a.cameraState?.awake === true || a.cameraState?.liveVision === true) {
      setLiveDockOpen(true);
      setPage('chat');
    }
  }, [a.cameraState]);
  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const data = ev.data;
      if (data && typeof data === 'object' && data.type === 'jaeger.open_browser' && typeof data.url === 'string' && data.url.trim()) {
        openBeside(data.url.trim());
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);
  useEffect(() => {
    const loadChars = () => {
      fetch('/v1/characters').then(r => r.ok ? r.json() : null).then(d => {
        if (!d) return;
        const coreName = d.identity?.ai_name || 'Jaeger';
        const list: Array<{ id: string; name: string; kind: 'flat' | 'vrm' | 'image'; model?: string; card?: string }> = [
          { id: 'jaeger', name: `${coreName} (Default)`, kind: 'flat' },
        ];
        for (const c of (d.characters || [])) {
          if (c.character_id && c.character_id !== 'jaeger') {
            const rawKind = String(c.avatar_kind || 'flat');
            const kind: 'flat' | 'vrm' | 'image' =
              rawKind === 'vrm' && c.model_url ? 'vrm'
              : (rawKind === 'image' || (!c.model_url && c.portrait)) && c.portrait ? 'image'
              : 'flat';
            list.push({
              id: c.character_id,
              name: c.name || c.character_id,
              kind,
              model: c.model_url || undefined,
              card: c.portrait || undefined,
            });
          }
        }
        setCharChoices(list);
      }).catch(() => undefined);
    };
    loadChars();
  }, [page, worn]);
  useEffect(() => {
    const tick = () => {
      health().then(setH);
      fetch('/v1/system/monitor').then(r => r.ok ? r.json() : null).then(d => {
        const cur = d?.current;
        if (cur) setSysSummary({
          cpu: Math.round(cur.cpu_pct ?? 0),
          gpu: Math.round(cur.gpu_utilization_pct ?? 0),
          ram: Math.round(cur.ram_used_pct ?? 0),
          swap: Number(cur.swap_used_gb ?? 0),
          pressure: String(cur.pressure_level || 'nominal'),
          vrmFps: Number(cur.vrm_recommended_fps ?? 30),
        });
      }).catch(() => undefined);
      if (!PILL) pending().then(p => { if (p.destination) setPage(p.destination.target === 'notifications' ? 'logs' : 'chat'); });
    };
    tick(); const t = setInterval(tick, 4000); return () => clearInterval(t);
  }, []);
  if (!cfg) return <div className="loading">Loading…</div>;
  const activeChoice = charChoices.find(c => c.id === worn);
  const packFace = cfg.faces.find(f => f.id === worn);
  const chosenFace = worn === 'jaeger' || !worn
    ? cfg.faces[0]
    : activeChoice?.kind === 'vrm' && (activeChoice.model || packFace?.model)
      ? { id: activeChoice.id, name: activeChoice.name, kind: 'vrm' as const, category: 'vrm' as const, model: activeChoice.model || packFace?.model, card: activeChoice.card || packFace?.card }
      : packFace
        ? packFace
        : activeChoice?.kind === 'image' && activeChoice.card
          ? { id: activeChoice.id, name: activeChoice.name, kind: 'image' as const, category: 'living' as const, card: activeChoice.card }
          : (activeChoice ? { ...cfg.faces[0], id: activeChoice.id, name: activeChoice.name, kind: 'flat' as const, category: 'core' as const } : cfg.faces[0]);
  // A fresh Jaeger has no characters yet; without this the whole screen failed to render.
  const face = chosenFace ?? { id: 'jaeger', name: 'Jaeger', kind: 'flat' as const, style: { eye: 'visor', mouth: 'grille', tint: [95, 224, 208], tint_mix: 0.6, accent: [129, 140, 248] } };
  const onWear = (id: string) => { wear(id).then(() => setWorn(id), () => undefined); };
  const effectiveVrmFps = sysSummary ? sysSummary.vrmFps : 60;

  const activeTopic = !PILL && topic?.session === session ? topic : null;
  const topicIndex = activeTopic?.live?.revision === a.historyRevision ? activeTopic.live.index :
    a.chat.messages.findIndex(message => message.id === undefined || message.id > (activeTopic?.afterId ?? 0));
  const topicView = activeTopic ? {key: activeTopic.key, start: topicIndex < 0 ? a.chat.messages.length : Math.min(topicIndex, a.chat.messages.length)} : null;
  const readAloud = async (text: string) => {
    speaker.stop();
    const res = await speakAloud(text);
    if (!res.pcm) return;
    speaker.play(res.pcm, res.rate || 24000);
    await speaker.idle();
  };
  const voicePhaseLabel: Record<VoicePhase, string> = {
    off: 'Voice',
    listening: 'Listening…',
    hearing: 'Hearing you…',
    thinking: 'Thinking…',
    speaking: 'Speaking…',
  };
  const livePanel = !PILL && (liveDockOpen || a.liveVoice || a.voiceError) ? (
    <div className="live-stack">
      {a.liveVoice || a.voiceError ? (
        <div className={`voice-mode-bar phase-${a.voicePhase}`} role="region" aria-label="Real-time voice conversation">
          <div className="voice-mode-status">
            <span className={`voice-phase-dot phase-${a.voicePhase}`} aria-hidden="true" />
            <strong>{a.voiceMuted ? 'Voice muted' : voicePhaseLabel[a.voicePhase]}</strong>
            <span className="voice-mode-meters" aria-hidden="true">
              {[0.55, 0.85, 1.0, 0.78, 0.5].map((w, idx) => (
                <span key={idx} style={{ transform: `scaleY(${Math.max(0.18, Math.min(1, (a.voiceMuted ? 0 : a.voiceLevel) * w * 1.4)).toFixed(2)})` }} />
              ))}
            </span>
            {a.voiceError ? <span className="voice-mode-err">{a.voiceError}</span> : <span className="voice-mode-hint">Hands-free · speak anytime to interrupt</span>}
          </div>
          <div className="voice-mode-actions">
            <button type="button" className={`live-pill${a.voiceMuted ? ' active' : ''}`} onClick={a.toggleVoiceMute} title={a.voiceMuted ? 'Unmute mic' : 'Mute mic'}>
              {a.voiceMuted ? <MicOff size={13} aria-hidden="true" /> : <Mic size={13} aria-hidden="true" />}
              <span>{a.voiceMuted ? 'Unmute' : 'Mute'}</span>
            </button>
            {a.voicePhase === 'speaking' || a.chat.busy ? (
              <button type="button" className="live-pill" onClick={a.interruptVoice} title="Interrupt Jaeger">
                <VolumeX size={13} aria-hidden="true" />
                <span>Interrupt</span>
              </button>
            ) : null}
            <button type="button" className="live-pill err" onClick={() => a.setLiveVoice(false)} title="End real-time voice mode">
              <PhoneOff size={13} aria-hidden="true" />
              <span>End voice</span>
            </button>
          </div>
        </div>
      ) : null}
      <LiveChatDock
        open={liveDockOpen}
        onClose={() => setLiveDockOpen(false)}
        cameraEvent={a.cameraState}
        observation={a.visionObs}
        liveVoice={a.liveVoice}
        onToggleLiveVoice={() => a.setLiveVoice(v => !v)}
        mic={a.mic}
        onMic={a.toggleMic}
        busy={a.chat.busy}
      />
    </div>
  ) : null;
  const chat = (
    <LayoutZones reveal={reveal}
      chatToggle={chatToggle} layout={layout} gateway={gateway} sid={layoutSession} change={setLayout} settings={()=>go('settings')}
      chat={<ChatModule chatRequest={chatRequest} tourRequest={tourRequest} onSessionChange={setLayoutSession} gateway={gateway} shortcuts="root" name={face.name || 'Jaeger'} simple={layout.mode==='simple'}
        startBlank={new URLSearchParams(location.search).has('welcome')}
        onRoutines={() => setPage('routines')} onTogglePane={() => setBrowserOpen(open=>!open)} onOpenLayouts={() => setLayoutsOpen(true)} onOpenSettings={(tab) => { showSettings({ tab: tab || '' }); setPage('settings'); }} />}
      overview={<AgentOverviewPane
        gateway={gateway}
        name={face.name || 'Jaeger'}
        online={bar.connection === 'connected'}
        status={a.chat.busy ? 'Working' : bar.connection === 'connected' ? 'Ready' : 'Offline'}
        avatarSrc={face.kind === 'vrm' && face.card ? face.card : 'jaeger-mark.svg'}
        onOpenRoutines={() => setPage('routines')}
        onAddPane={() => setLayoutsOpen(true)}
      />}
      routines={<Routines gateway={gateway} />}
      worldview={<Suspense fallback={<p className="nx-zone-empty">Loading Worldview…</p>}><LazyWorldviewPane gateway={gateway} sessionId={layoutSession} /></Suspense>}
      onLayouts={() => setLayoutsOpen(true)}

      logs={<EventLog gateway={gateway}/>}
      browserUrl={browserTarget?.url ?? null}
      onRemove={(zone) => setLayout(removePane(layout, zone))}
    />
  );
  if (PILL) return <div className="pill-app"><div className="pill-orb"><span className={`dot ${a.chat.busy ? 'busy' : h?.ready ? 'ok' : ''}`} /></div>{chat}</div>;

  const agent = (
    <div className="agentic">
      <h3>Agent</h3>
      <dl>
        <dt>Brain</dt><dd>{h?.brain ?? '—'}</dd>
        <dt>Gateway</dt><dd>{cfg.gateway}</dd>
        <dt>Session</dt><dd>{h?.session ?? '—'}</dd>
        <dt>Hearing</dt><dd>{h?.hearing ?? '—'}</dd>
        <dt>Voice</dt><dd>{h?.voice ?? '—'}</dd>
        {h?.why ? <><dt>Why</dt><dd>{h.why}</dd></> : null}
      </dl>
      <h3>Activity</h3>
      <ol className="activity">{a.seen.length ? a.seen.map((s, i) => <li key={i}><time>{s.at}</time><b>{s.kind}</b> {s.text}</li>) : <li className="dim">Nothing yet.</li>}</ol>
    </div>
  );
  // Unmount Stage completely when avatarPosition is 'hidden' so zero Metal/WebGL GPU resources are consumed!
  const stage = avatarPosition !== 'hidden' ? (
    <section className="pane stage avatar" data-live-voice={a.liveVoice || undefined}>
      <Stage look={face} mood={a.mood} level={speaker.level} vowels={speaker.vowels} playing={speaker.current} action={a.avatarAction} affect={a.avatarAffect} hud={a.avatarHud} maxFps={effectiveVrmFps} degraded={sysSummary?.pressure === 'high' || sysSummary?.pressure === 'critical'} offline={h !== null && !h.ready} />
    </section>
  ) : null;
  const destination = destinations.find(item => item.id === page) ?? MARKET_ITEMS.find(item=>item.id===page);
  const activeOfficeTab = OFFICE_TABS.find(t => t.id === officeTab) ?? OFFICE_TABS[0];
  const activeMacTab = MAC_TABS.find(t => t.id === macTab) ?? MAC_TABS[0];

  function go(id:string,sid?:string){
    openFooter(null);
    if(id==='settings'||id.startsWith('settings:')){
      showSettings({tab:id.split(':')[1]||''});setPage('settings');return;
    }
    if(id==='chat'&&sid)requestChat({sid});
    setPage(id);
  }
  const View=Object.hasOwn(sidebarViews,page)?sidebarViews[page as keyof typeof sidebarViews]:null;
  const navProps={gateway,go,back:()=>go('chat')};
  const Popup=footerTarget?.panel==='account'?NavAccount:footerTarget?.panel==='notifications'?NavNotifications:null;
  const body = page === 'chat' ? <>{stage}<section className="pane">{chat}</section></>
    : page === 'work' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="Work sections">
            <button type="button" aria-pressed={workTab === 'queue'} onClick={() => setWorkTab('queue')}><Workflow size={14} strokeWidth={1.75} /><span>Work &amp; Queue</span></button>
            <button type="button" aria-pressed={workTab === 'routines'} onClick={() => setWorkTab('routines')}><Clock size={14} strokeWidth={1.75} /><span>Routines</span></button>
            <button type="button" aria-pressed={workTab === 'inbox'} onClick={() => setWorkTab('inbox')}><InboxIcon size={14} strokeWidth={1.75} /><span>Inbox</span></button>
            <button type="button" aria-pressed={workTab === 'office'} onClick={() => setWorkTab('office')}><Building2 size={14} strokeWidth={1.75} /><span>Live Office</span></button>
          </nav>
          {workTab === 'routines' ? <div className="nd-view"><NavRoutines {...navProps} /></div>
            : workTab === 'inbox' ? <div className="nd-view"><NavInbox {...navProps} /></div>
            : workTab === 'office' ? <LiveOffice onOpenChat={() => setPage('chat')} onOpenWork={() => setWorkTab('queue')} onOpenLogs={() => setPage('logs')} />
            : <div className="nx-settings-scroll"><Work session={session} canJump={id => a.chat.messages.some(message => message.id === id && message.role === 'user')} onCoachDraft={text => { setCoachingDraft(text); setPage('chat'); }} onJump={messageId => { setChatJump({messageId, request: ++request.current}); setPage('chat'); }} /></div>}
        </div>
      </section>
    : page === 'research' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="Research sections">
            <button type="button" aria-pressed={researchTab === 'library'} onClick={() => setResearchTab('library')}><File size={14} strokeWidth={1.75} /><span>Library</span></button>
            <button type="button" aria-pressed={researchTab === 'feed'} onClick={() => setResearchTab('feed')}><Rss size={14} strokeWidth={1.75} /><span>Feed</span></button>
          </nav>
          {researchTab === 'library' ? <div className="nd-view"><NavLibrary {...navProps} /></div>
            : <iframe className="tab-page" title="Feed" src="/feed?nexus=1" />}
        </div>
      </section>
    : page === 'studio' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="Studio sections">
            {['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname) && (
              <a className="ghost link" href="http://127.0.0.1:34176/" target="_blank" rel="noopener noreferrer">
                <Clapperboard size={16} aria-hidden="true" /> Creator Studio ↗
              </a>
            )}
            {OFFICE_TABS.map(tab => (
              <button key={tab.id} type="button" aria-pressed={activeOfficeTab.id === tab.id} onClick={() => setOfficeTab(tab.id)}>{tab.icon}<span>{tab.label}</span></button>
            ))}
          </nav>
          {activeOfficeTab.id === 'office' ? <LiveOffice onOpenChat={() => setPage('chat')} onOpenWork={() => { setWorkTab('queue'); setPage('work'); }} onOpenLogs={() => setPage('logs')} />
            : activeOfficeTab.id === 'work' ? <div className="nx-settings-scroll"><Work session={session} canJump={id => a.chat.messages.some(message => message.id === id && message.role === 'user')} onCoachDraft={text => { setCoachingDraft(text); setPage('chat'); }} onJump={messageId => { setChatJump({messageId, request: ++request.current}); setPage('chat'); }} /></div>
            : <iframe key={activeOfficeTab.id} className="tab-page" title={activeOfficeTab.label} src={activeOfficeTab.path + '?nexus=1'} />}
        </div>
      </section>
    : page === 'machine' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="Machine sections">
            {MAC_TABS.map(tab => (
              <button key={tab.id} type="button" aria-pressed={activeMacTab.id === tab.id} onClick={() => setMacTab(tab.id)}>{tab.icon}<span>{tab.label}</span></button>
            ))}
            <button type="button" aria-pressed={false} onClick={() => setPage('logs')}><ScrollText size={14} strokeWidth={1.75} /><span>Logs</span></button>
          </nav>
          <div className="nx-settings-scroll">
            {activeMacTab.id === 'stack' ? <><Shell webui={location.origin} only="stack" />{agent}</> : <Shell webui={location.origin} only={activeMacTab.id} />}
          </div>
        </div>
      </section>
    : page === 'office' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="Office sections">
            {OFFICE_TABS.map(tab => (
              <button key={tab.id} type="button" aria-pressed={activeOfficeTab.id === tab.id} onClick={() => setOfficeTab(tab.id)}>
                {tab.icon}<span>{tab.label}</span>
              </button>
            ))}
          </nav>
          {activeOfficeTab.id === 'office' ? (
            <LiveOffice
              onOpenChat={() => setPage('chat')}
              onOpenWork={() => setOfficeTab('work')}
              onOpenLogs={() => setPage('logs')}
            />
          ) : activeOfficeTab.id === 'work' ? (
            <div className="nx-settings-scroll">
              <Work session={session}
                canJump={id => a.chat.messages.some(message => message.id === id && message.role === 'user')}
                onCoachDraft={text => { setCoachingDraft(text); setPage('chat'); }}
                onJump={messageId => { setChatJump({messageId, request: ++request.current}); setPage('chat'); }} />
            </div>
          ) : (
            <iframe key={activeOfficeTab.id} className="tab-page" title={activeOfficeTab.label} src={activeOfficeTab.path + '?nexus=1'} />
          )}
        </div>
      </section>
    : page === 'logs' ? <section className="pane page">
        <Logs onOpenOfficeWork={() => { setOfficeTab('work'); setPage('office'); }} />
      </section>
    : page === 'mac' ? <section className="pane">
        <div className="nx-workspace-settings">
          <nav className="nx-settings-tabs" aria-label="This Mac sections">
            {MAC_TABS.map(tab => (
              <button key={tab.id} type="button" aria-pressed={activeMacTab.id === tab.id} onClick={() => setMacTab(tab.id)}>
                {tab.icon}<span>{tab.label}</span>
              </button>
            ))}
          </nav>
          <div className="nx-settings-scroll">
            {activeMacTab.id === 'stack' ? (
              <>
                <Shell webui={location.origin} only="stack" />
                {agent}
              </>
            ) : (
              <Shell webui={location.origin} only={activeMacTab.id} />
            )}
          </div>
        </div>
      </section>
    : page === 'settings' ? <SettingsHome request={settingsRequest} gateway={gateway} legacy={SETTINGS_TABS} mac={<Settings />} close={()=>setPage(previous.current)} layouts={()=>setLayoutsOpen(true)}/>
    : View ? <div className="nd-view" key={page}><View {...navProps}/></div>
    : page==='market'? <div className="nd-view"><NavMarket {...navProps} items={MARKET_ITEMS} pinned={marketTabs.ids} busy={marketTabs.busy} note={marketTabs.note||''} toggle={id=>void marketTabs.toggle(id)}/></div>
    : destination?.path ? <div className="nd-view"><section className="ns"><h1>{destination.label}</h1><p>This add-on is unavailable on this gateway.</p><button onClick={()=>go('market')}>Back to Jaeger Market</button></section></div>
    : <section className="pane page"><Shell webui={location.origin} only={page} /></section>;

  const up = bar.connection === 'connected' ? 'connected' as const : 'offline' as const;
  return (
    <>
    <AppShell id="jaeger-ai" brand={{ name: 'Jaeger', suffix: 'AI', mark: 'jaeger-mark.svg' }} sections={navigation} palette={{load:()=>gateway.listSessions(),select:(id,sid)=>{
        if(id==='layouts'){setPage('chat');setLayoutsOpen(true);}
        else if(sid||id==='new'){requestChat({sid});setPage('chat');}
        else go(id);
      }}} addons={MARKET_ITEMS.filter(item=>marketTabs.ids.includes(item.id))} current={page} onSelect={id=>{if(id==='chat'&&page==='chat')toggleChats(n=>n+1);else go(id);}}
      settings={{ id: 'settings', label: 'Settings', icon: 'settings' }}
      profile={{ name: face.name, detail: bar.connection === 'connected' ? `Gateway ${bar.facts.version ? `v${bar.facts.version}` : ''}` : 'Gateway offline', avatar: face.kind === 'vrm' && face.card ? face.card : 'jaeger-mark.svg', connection: up }}
      closeNavigationRequest={tourRequest} notifications={bar.unread} account={bar.account} onFooter={(panel,anchor)=>openFooter(old=>old?.panel===panel?null:{panel,anchor})}
      status={{
        name: cfg.title,
        connection: up,
        message: <StatusBar bar={bar} sid={layoutSession} api={gateway.footer} target={Popup?null:footerTarget} open={openFooter}
          intro={()=>{openFooter(null);setPage('chat');tour(n=>n+1);}}
          files={()=>{
            openFooter(null);setPage('chat');revealPath({path:bar.cwd});
            const shape=layout.shape??layout.template;
            if(shape!=='focus'&&shape!=='quad'&&!Object.values(layout.zones).includes('files')){
              const zone=!layout.zones.right?'right':!layout.zones.bottom2?'bottom2':!layout.zones.bottom?'bottom':layout.zones.right==='terminal'?'bottom2':'right';
              setLayout({...layout,zones:{...layout.zones,[zone]:'files'}});
            }
          }}/>,
        company: cfg.company,
      }}>
      <BesideChat.Provider value={openBeside}>
        <div className="nx-workspace" data-mode={layout.mode} data-page={page} data-browser={browserOpen} data-live-voice={a.liveVoice || undefined}>
          <header className="nx-compact-header" aria-label="Workspace header">
            <button
              type="button"
              className="nx-compact-btn nx-compact-drawer-btn"
              aria-label="Open navigation"
              aria-controls="nexus-navigation"
              onClick={() => window.dispatchEvent(new CustomEvent('jaeger:open-nav-drawer'))}
            >
              <Menu size={20} strokeWidth={1.75} />
            </button>
            <button
              type="button"
              className="nx-compact-identity"
              aria-label="Jaeger agent details"
              onClick={() => { if (page === 'chat') toggleChats(n => n + 1); else go('chat'); }}
            >
              <img className="nx-compact-avatar" src={face.kind === 'vrm' && face.card ? face.card : 'jaeger-mark.svg'} alt="" width={28} height={28} />
              <span className="nx-compact-name">{face.name || 'Jaeger'}</span>
              {a.liveVoice ? <span className="nx-compact-voice-state">{voicePhaseLabel[a.voicePhase]}</span> : null}
            </button>
            <div className="nx-compact-actions">
              <button
                type="button"
                className="nx-compact-btn"
                aria-label="More chat actions"
                aria-expanded={compactMenuOpen}
                aria-haspopup="menu"
                onClick={() => setCompactMenuOpen(o => !o)}
              >
                <Ellipsis size={20} strokeWidth={1.75} />
              </button>
              <button
                type="button"
                className={"nx-compact-btn nx-compact-voice-btn" + (a.liveVoice ? " active" : "")}
                aria-label={a.liveVoice ? 'End voice call' : 'Start voice call'}
                aria-pressed={a.liveVoice}
                onClick={() => a.setLiveVoice(v => !v)}
              >
                <Radio size={18} strokeWidth={1.75} />
              </button>
            </div>
            {compactMenuOpen && (
              <div className="nx-compact-menu" role="menu" aria-label="Chat actions">
                <button type="button" role="menuitem" onClick={() => { setCompactMenuOpen(false); void startTopic(); }}>New topic</button>
                <button type="button" role="menuitem" onClick={() => { setCompactMenuOpen(false); toggleChats(n => n + 1); }}>Chat list</button>
                <button type="button" role="menuitem" onClick={() => { const next = avatarPosition === 'hidden' ? 'above' : 'hidden'; setAvatarPosition(next); localStorage.setItem('nexus.avatar.position', next); setCompactMenuOpen(false); }}>
                  {avatarPosition === 'hidden' ? 'Show avatar dock' : 'Hide avatar dock'}
                </button>
                <button type="button" role="menuitem" onClick={() => { setCompactMenuOpen(false); setLiveDockOpen(o => !o); }}>Live camera</button>
                <button type="button" role="menuitem" onClick={() => { setCompactMenuOpen(false); setBrowserOpen(o => !o); }}>Toggle browser</button>
              </div>
            )}
          </header>
          <div className="workspace-topbar">
            {page === 'chat' && <>
              <div className="workspace-chat-identity" title={`${face.name} · ${a.chat.status}`}>
                <b>{face.name}</b>
                <span className={`dot ${a.chat.busy ? 'busy' : ''}`} aria-hidden="true" />
                <span>{a.chat.status}</span>
              </div>
              <button className="ghost workspace-new-chat" type="button" onClick={() => void startTopic()}
                disabled={!session || topicPending || a.chat.busy || a.mic || run.active || run.queue.length > 0}>
                {topicPending ? 'Starting…' : 'New topic'}
              </button>
              <button
                className={`ghost workspace-voice-btn${a.liveVoice ? ' active' : ''}`}
                type="button"
                aria-pressed={a.liveVoice}
                title="Real-time hands-free Voice Conversation mode (continuous VAD + instant barge-in + streaming Kokoro TTS)"
                onClick={() => a.setLiveVoice(v => !v)}
              >
                <Radio size={14} aria-hidden="true" />
                <span>{a.liveVoice ? voicePhaseLabel[a.voicePhase] : 'Voice'}</span>
                {a.liveVoice ? <span className="live-dot on" aria-hidden="true" /> : null}
              </button>
              <button
                className={`ghost workspace-live-btn${liveDockOpen || a.cameraState?.awake ? ' active' : ''}`}
                type="button"
                aria-pressed={liveDockOpen}
                title="Live camera stream, visual identification & gimbal follow"
                onClick={() => setLiveDockOpen(o => !o)}
              >
                <Video size={14} aria-hidden="true" />
                <span>Live</span>
                {a.cameraState?.awake ? <span className="live-dot on" aria-hidden="true" /> : null}
              </button>
              <div className="avatar-position" role="group" aria-label="Avatar controls">
                <span>Avatar</span>
                <select aria-label="Active character" value={worn || 'jaeger'} onChange={event => onWear(event.target.value)}>
                  {(() => {
                    type AvatarOpt = { id: string; name: string; category: 'core' | 'vrm' | 'living' };
                    const catOf = (f: { kind?: string; category?: string }): 'core' | 'vrm' | 'living' => {
                      if (f.category === 'core' || f.category === 'vrm' || f.category === 'living') return f.category;
                      if (f.kind === 'vrm') return 'vrm';
                      if (f.kind === 'video' || f.kind === 'image') return 'living';
                      return 'core';
                    };
                    const seen = new Set<string>();
                    const merged: AvatarOpt[] = [];
                    // Prefer canonical avatar/v1 pack metadata (from cfg.faces) first so upgraded procedural/video packs keep their true tier
                    for (const f of cfg.faces) {
                      if (!seen.has(f.id)) {
                        seen.add(f.id);
                        merged.push({ id: f.id, name: f.name, category: catOf(f) });
                      }
                    }
                    for (const c of charChoices) {
                      if (!seen.has(c.id)) {
                        seen.add(c.id);
                        merged.push({ id: c.id, name: c.name, category: catOf(c) });
                      }
                    }
                    const groups: Array<{ key: 'core' | 'vrm' | 'living'; label: string }> = [
                      { key: 'core', label: 'Core & Procedural' },
                      { key: 'vrm', label: '3D VRM' },
                      { key: 'living', label: 'Video & Living Portraits' },
                    ];
                    return groups.map(g => {
                      const items = merged.filter(o => o.category === g.key);
                      if (!items.length) return null;
                      return (
                        <optgroup key={g.key} label={`${g.label} (${items.length})`}>
                          {items.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                        </optgroup>
                      );
                    });
                  })()}
                </select>
                <select aria-label="Avatar position" value={avatarPosition} onChange={event => {
                  const position = event.target.value;
                  setAvatarPosition(position);
                  localStorage.setItem('nexus.avatar.position', position);
                }}>
                  <option value="beside">Beside</option>
                  <option value="above">Above</option>
                  <option value="hidden">Hidden</option>
                </select>
              </div>
            </>}
            <button type="button" className="browser-toggle" aria-controls="nexus-browser-pane"
              aria-expanded={browserOpen} aria-pressed={browserOpen} aria-label="Toggle browser pane" title={browserOpen ? 'Hide browser pane' : 'Show browser pane'}
              onClick={() => setBrowserOpen(open => !open)}>
              <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="3" /><path d="M15 4v16" />
              </svg>
            </button>
          </div>
          <div data-stage={avatarPosition} className={`panes ${page === 'chat' ? 'avatar-chat' : 'one'}`}>{body}</div>
          <BrowserPane open={browserOpen} target={browserTarget} close={()=>setBrowserOpen(false)} reference={url=>{
            setPage('chat'); setReference({url,request:++request.current});
          }} />
        </div>
      </BesideChat.Provider>
    </AppShell>
    {Popup&&footerTarget&&<Popup key={footerTarget.panel} gateway={gateway} go={go} back={()=>openFooter(null)} anchor={footerTarget.anchor} account={bar.account} refresh={bar.refresh}/>}
      {layoutsOpen ? <LayoutEditor layout={layout} onChange={setLayout} onReset={() => setLayout({...emptyLayout(),mode:layout.mode,custom:layout.custom})} onClose={() => setLayoutsOpen(false)} /> : null}
    </>
  );
}

createRoot(document.getElementById('root')!).render(<App />);