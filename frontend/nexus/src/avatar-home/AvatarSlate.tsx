import { takeHomeVoice } from '../voice/iosStart.ts';
// Full-screen, calm, single-character Avatar Home slate (Workstream H Design).
// Default Home experience — never gated behind a switch, requires zero camera permission,
// and works with camera, live-vision, and people-recognition modules OFF.

import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Bell, Bot, ChevronDown, Mic, SlidersHorizontal, Sparkles, Square, VolumeX } from 'lucide-react';
import type { Gateway } from '../gateway/types.ts';
import type { Face } from '../gateway/agent.ts';
import type { RuntimeSnapshot } from '../runtime/types.ts';
import type { LiveVowels, Playing } from '../voice.ts';
import { Vrm } from '../Vrm.tsx';
import { StatusRing } from '../voice/StatusRing.tsx';
import { voiceSessionStore, type VoiceSessionStore } from '../voice/voiceSessionStore.ts';
import type { VoiceState, VoiceDoor } from '../voice/voiceSessionClient.ts';
import { useHomeLiveVoice } from '../voice/useHomeLiveVoice.ts';
import { useLiveWorkFeed } from '../work/useLiveWorkFeed.ts';
import {
  avatarPackToFace,
  characterToFace,
  listAvatarPacks,
  listCharacters,
  resolveActiveCharacter,
  type CharactersCatalogResponse,
} from '../gateway/characters.ts';
import { CharacterProfilesDrawer } from '../overview/CharacterProfilesDrawer.tsx';
import {
  getSIConfig,
  listLocalPortraitCharacters,
  setAvatarLoopCharacter,
  setSIProactivity,
  startAvatarLoop,
  stopAvatarLoop,
  subscribeAvatarLoopEvents,
  subscribeSIImpulses,
  type AvatarLoopEvent,
  type SIImpulseEvent,
  type SIProactivityMode,
} from '../gateway/avatarHomeClient.ts';
import {
  AVATAR_CAMERA_REQUIRED,
  getBundledCharacters,
  mergeLocalPortraitCharacters,
  resolveDefaultCharacter,
  resolveEffectiveRenderMode,
  selectCharacterById,
  type AvatarManifestCharacter,
} from './avatarSlateModel.ts';
import { usePresenter } from './usePresenter.ts';
import { CharacterPicker } from './CharacterPicker.tsx';
import './avatar-home.css';
import './immersive.css';

const LazyStage = lazy(() => import('../Stage.tsx').then((m) => ({ default: m.Stage })));

export interface AvatarSlateProps {
  brief?: React.ReactNode; focusVoice?: boolean;
  initialProfiles?: boolean;
  gateway?: Gateway;
  navigate?: (id: string) => void;
  characters?: readonly AvatarManifestCharacter[];
  initialCharacterId?: string;
  voiceStore?: VoiceSessionStore;
  runtime?: RuntimeSnapshot;
  level?: () => number;
  vowels?: () => LiveVowels;
  playing?: () => Playing | null;
}

const EMPTY_PLAYING = (): Playing | null => null;
const ZERO_LEVEL = () => 0;
const ZERO_VOWELS = (): LiveVowels => ({ aa: 0, ee: 0, ih: 0, oh: 0, ou: 0, energy: 0 });
const CHARACTER_STORAGE_KEY = 'jaeger.avatarHome.character.v1';

function readStoredCharacterId(): string | null {
  try {
    return window.localStorage.getItem(CHARACTER_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredCharacterId(id: string): void {
  try {
    window.localStorage.setItem(CHARACTER_STORAGE_KEY, id);
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

function PortraitPresence({
  character,
  state,
}: {
  character: AvatarManifestCharacter;
  state: VoiceState;
}) {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [character.id, character.portraitUrl]);

  if (!character.portraitUrl || imgFailed) {
    return <ProceduralPresence character={character} state={state} />;
  }

  return (
    <div
      className="jg-avatar-portrait"
      data-state={state}
      data-character={character.id}
    >
      <div className="jg-avatar-portrait-halo" aria-hidden="true" />
      <div className="jg-avatar-portrait-ring" aria-hidden="true" />
      <div className="jg-avatar-portrait-frame">
        <img
          src={character.portraitUrl}
          alt={character.name}
          className="jg-avatar-portrait-img"
          decoding="async"
          onError={() => setImgFailed(true)}
        />
      </div>
      <span className="jg-avatar-presence-name">{character.name}</span>
      <span className="jg-avatar-presence-role">{character.role}</span>
    </div>
  );
}

function ProceduralPresence({
  character,
  state,
}: {
  character: AvatarManifestCharacter;
  state: VoiceState;
}) {
  return (
    <div
      className="jg-avatar-procedural"
      data-state={state}
      data-character={character.id}
      role="img"
      aria-label={`${character.name} presence (${state})`}
    >
      <div className="jg-avatar-orb-halo" aria-hidden="true" />
      <div className="jg-avatar-orb-ring jg-avatar-orb-ring--outer" aria-hidden="true" />
      <div className="jg-avatar-orb-ring jg-avatar-orb-ring--inner" aria-hidden="true" />
      <div className="jg-avatar-orb-core" aria-hidden="true">
        <svg
          className="jg-avatar-silhouette"
          viewBox="0 0 120 120"
          fill="none"
          aria-hidden="true"
        >
          <circle cx="60" cy="44" r="18" className="jg-avatar-silhouette-head" />
          <path
            d="M28 98 C30 76, 44 68, 60 68 C76 68, 90 76, 92 98"
            className="jg-avatar-silhouette-shoulders"
          />
        </svg>
      </div>
      <span className="jg-avatar-presence-name">{character.name}</span>
      <span className="jg-avatar-presence-role">{character.role}</span>
    </div>
  );
}

export function AvatarSlate({
  brief, focusVoice, initialProfiles = false,
  gateway,
  navigate,
  characters: propCharacters,
  initialCharacterId,
  voiceStore = voiceSessionStore,
  runtime,
  level = ZERO_LEVEL,
  vowels = ZERO_VOWELS,
  playing = EMPTY_PLAYING,
}: AvatarSlateProps) {
  const [localPortraits, setLocalPortraits] = useState<Awaited<ReturnType<typeof listLocalPortraitCharacters>>>([]);
  const [vrmPacks, setVrmPacks] = useState<AvatarManifestCharacter[]>([]);
  const [catalog, setCatalog] = useState<CharactersCatalogResponse | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState('');
  const [profilesOpen, setProfilesOpen] = useState(initialProfiles);
  const [droidMode, setDroidMode] = useState(false);
  useEffect(() => {
    if (!droidMode) return;
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setDroidMode(false); };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [droidMode]);
  const [proactivity, setProactivity] = useState<SIProactivityMode>('balanced');
  const [latestImpulse, setLatestImpulse] = useState<SIImpulseEvent | null>(null);
  const lastSpokenSeqRef = useRef<number>(0);

  const loadCatalog = useCallback(async () => {
    setCatalogLoading(true);
    try {
      const [res, packs] = await Promise.all([
        listCharacters().catch(() => null),
        listAvatarPacks().catch(() => []),
      ]);
      if (res) setCatalog(res);
      const packChars: AvatarManifestCharacter[] = packs
        .map(avatarPackToFace)
        .filter((f): f is Face => Boolean(f && f.model))
        .map((f) => ({
          id: `vrm-pack-${f.id}`,
          name: f.name,
          role: '3D VRM Pack',
          default: false,
          renderMode: 'vrm',
          licenseBasis: 'User-installed local VRM pack',
          creator: 'Local VRM',
          vrmPath: f.model ?? null,
          portraitUrl: null,
          sourceVroidPath: null,
          specialTermsParts: [],
          sha256: null,
        }));
      setVrmPacks(packChars);
      setCatalogError('');
    } catch (err) {
      setCatalogError(err instanceof Error ? err.message : 'Character profiles unavailable.');
    } finally {
      setCatalogLoading(false);
    }
  }, []);

  useEffect(() => {
    if (propCharacters && propCharacters.length > 0) return;
    let active = true;
    void listLocalPortraitCharacters().then((items) => {
      if (active && items.length > 0) setLocalPortraits(items);
    });
    void loadCatalog();
    return () => {
      active = false;
    };
  }, [propCharacters, loadCatalog]);

  const characters = useMemo(() => {
    if (propCharacters && propCharacters.length > 0) return propCharacters;
    const withPortraits = mergeLocalPortraitCharacters(getBundledCharacters(), localPortraits);
    if (vrmPacks.length === 0) return withPortraits;
    const seen = new Set(withPortraits.map((c) => c.id));
    return [...withPortraits, ...vrmPacks.filter((p) => !seen.has(p.id))];
  }, [propCharacters, localPortraits, vrmPacks]);

  const [selectedId, setSelectedId] = useState<string>(() => {
    const preferred = initialCharacterId ?? readStoredCharacterId();
    if (preferred) return preferred;
    return resolveDefaultCharacter(getBundledCharacters()).id;
  });
  const [pickerOpen, setPickerOpen] = useState(false);
  const [loopId, setLoopId] = useState<string | null>(null);
  const [loopStateOverride, setLoopStateOverride] = useState<VoiceState | null>(null);
  const [caption, setCaption] = useState<string>('');
  const voiceAttempt = useRef(0);
  const runningLoop = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);

  const pickerTriggerRef = useRef<HTMLButtonElement>(null);
  const unsubscribeEventsRef = useRef<(() => void) | null>(null);

  const voiceSnap = useSyncExternalStore(
    (listener) => voiceStore.subscribe(listener),
    () => voiceStore.getSnapshot(),
    () => voiceStore.getSnapshot(),
  );

  const selected = useMemo(
    () => selectCharacterById(characters, selectedId),
    [characters, selectedId],
  );

  const activeProfile = resolveActiveCharacter(catalog);
  const liveVoice = useHomeLiveVoice({
    gateway,
    sessionId: runtime?.activeSessionId,
    voiceId: activeProfile?.voice_id,
  });

  useEffect(() => {
    if (!gateway) return;
    let active = true;
    void getSIConfig().then((cfg) => {
      if (active && cfg) setProactivity(cfg.proactivity);
    });
    const unsub = subscribeSIImpulses((impulse) => {
      if (!active) return;
      setLatestImpulse(impulse);
      if (impulse.should_speak && impulse.seq > lastSpokenSeqRef.current) {
        if (liveVoice.speakProactive(impulse.spoken_text || impulse.summary)) {
          lastSpokenSeqRef.current = impulse.seq;
        }
      }
    });
    return () => {
      active = false;
      unsub();
    };
  }, [gateway, liveVoice.speakProactive]);

  const handleCycleProactivity = useCallback(async () => {
    const order: SIProactivityMode[] = ['quiet', 'balanced', 'proactive'];
    const next = order[(order.indexOf(proactivity) + 1) % order.length]!;
    setProactivity(next);
    await setSIProactivity(next);
  }, [proactivity]);

  useEffect(() => {
    const onCoverAction = (e: Event) => {
      const action = (e as CustomEvent<{ action?: string }>).detail?.action;
      if (action === 'home-proactivity') {
        void handleCycleProactivity();
      } else if (action === 'home-droid') {
        setDroidMode((prev) => !prev);
      } else if (action === 'home-profiles') {
        setProfilesOpen((prev) => !prev);
      }
    };
    window.addEventListener('jaeger:cover-rail-action', onCoverAction);
    return () => window.removeEventListener('jaeger:cover-rail-action', onCoverAction);
  }, [handleCycleProactivity]);

  const liveWork = useLiveWorkFeed();
  const runningRuns = useMemo(
    () => (liveWork.snapshot?.runs ?? []).filter((r) => r.status === 'running' || r.status === 'queued'),
    [liveWork.snapshot],
  );
  const waitingRuns = useMemo(
    () => (liveWork.snapshot?.runs ?? []).filter((r) => r.status === 'waiting_approval'),
    [liveWork.snapshot],
  );

  useEffect(() => {
    voiceStore.updateSignals({ activeWorkers: runningRuns.length });
  }, [runningRuns.length, voiceStore]);

  const voiceActive = liveVoice.active || voiceSnap.active;
  const effectiveState: VoiceState = voiceActive
    ? liveVoice.phase === 'speaking'
      ? 'speaking'
      : liveVoice.phase === 'thinking' || liveVoice.phase === 'transcribing'
        ? 'thinking'
        : liveVoice.phase === 'hearing' || liveVoice.phase === 'listening'
          ? 'listening'
          : (loopStateOverride ?? voiceSnap.state)
    : runningRuns.length > 0
      ? 'working'
      : 'off';

  const renderMode = resolveEffectiveRenderMode(selected);

  const vrmFace = useMemo<Face | null>(() => {
    if (renderMode !== 'vrm' || !selected.vrmPath) return null;
    return {
      id: selected.id,
      name: selected.name,
      kind: 'vrm',
      category: 'vrm',
      model: selected.vrmPath,
    };
  }, [renderMode, selected.id, selected.name, selected.vrmPath]);

  const previewModel = !droidMode && !voiceActive && !runtime?.estop.active && vrmPacks.some(p => p.id === selected.id)
    ? vrmFace?.model : undefined;
  const presenter = usePresenter(gateway, previewModel);
  const audition = presenter.phase === 'playing';
  const stopLoopResources = useCallback(
    async (activeLoopId: string | null) => {
      unsubscribeEventsRef.current?.();
      unsubscribeEventsRef.current = null;
      runningLoop.current = null;
      setLoopId(null);
      setLoopStateOverride(null);
      if (activeLoopId) {
        await stopAvatarLoop(activeLoopId).catch(() => undefined);
      }
    },
    [],
  );

  useEffect(() => {
    return () => {
      voiceAttempt.current += 1;
      if (runningLoop.current) void stopAvatarLoop(runningLoop.current).catch(() => undefined);
      runningLoop.current = null;
      unsubscribeEventsRef.current?.();
      unsubscribeEventsRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!voiceActive && runningLoop.current) void stopLoopResources(runningLoop.current);
  }, [voiceActive, stopLoopResources]);

  const handleLoopEvent = useCallback((event: AvatarLoopEvent) => {
    if (event.type === 'avatar.loop.state' && event.state) {
      setLoopStateOverride(event.state);
      return;
    }
    if (event.type === 'avatar.transcript' && typeof event.text === 'string') {
      const text = event.text.trim();
      if (text) setCaption(text);
    }
  }, []);

  const handleToggleTalk = useCallback(async (door: VoiceDoor = 'composer') => {
    if (busy && !voiceActive) return;
    const attempt = ++voiceAttempt.current;
    setBusy(true);
    try {
      if (voiceActive) {
        liveVoice.stop();
        await stopLoopResources(loopId);
        await voiceStore.close();
        setCaption('');
        return;
      }

      if (gateway) {
        if (!(await liveVoice.toggle(door))) return;
      } else {
        if (!(await voiceStore.openDoor('composer'))) return;
      }

      if (attempt !== voiceAttempt.current) return;
      const activeVoiceId = voiceStore.getSnapshot().session?.voice_session_id;
      const started = await startAvatarLoop({
        characterId: selected.id,
        voiceSessionId: activeVoiceId,
      });

      if (started.ok && started.data.loop_id) {
        const nextLoopId = started.data.loop_id;
        if (attempt !== voiceAttempt.current || !voiceStore.getSnapshot().active) {
          await stopAvatarLoop(nextLoopId).catch(() => undefined);
          return;
        }
        runningLoop.current = nextLoopId;
        setLoopId(nextLoopId);
        unsubscribeEventsRef.current?.();
        unsubscribeEventsRef.current = subscribeAvatarLoopEvents(
          nextLoopId,
          handleLoopEvent,
          () => {
            setLoopStateOverride(null);
          },
        );
      }
    } finally {
      if (attempt === voiceAttempt.current) setBusy(false);
    }
  }, [busy, gateway, handleLoopEvent, liveVoice, loopId, selected.id, stopLoopResources, voiceActive, voiceStore]);

  useEffect(() => {
    if (!focusVoice) return;
    let mounted = true;
    const start = () => queueMicrotask(() => {
      if (!mounted) return;
      const door = takeHomeVoice();
      if (door && !document.hidden && !busy && !voiceActive && !liveVoice.active) void handleToggleTalk(door);
    });
    window.addEventListener('jaeger:home-voice-ready', start);
    start();
    return () => { mounted = false; window.removeEventListener('jaeger:home-voice-ready', start); };
  }, [focusVoice, busy, voiceActive, liveVoice.active, handleToggleTalk]);

  const handleSelectCharacter = useCallback(
    (nextId: string) => {
      const next = selectCharacterById(characters, nextId);
      setSelectedId(next.id);
      writeStoredCharacterId(next.id);
      if (loopId) {
        void setAvatarLoopCharacter(loopId, next.id).catch(() => undefined);
      }
      if (voiceSnap.active && next.id !== 'jaeger') {
        void voiceStore.addressTeammate(next.id).catch(() => undefined);
      }
    },
    [characters, loopId, voiceSnap.active, voiceStore],
  );

  const liveCaption =
    liveVoice.error ||
    liveVoice.lastReply ||
    caption ||
    (liveVoice.phase === 'connecting'
      ? 'Connecting full-duplex voice…'
      : liveVoice.phase === 'hearing'
        ? 'Hearing you…'
        : liveVoice.phase === 'transcribing'
          ? 'Understanding…'
          : effectiveState === 'listening'
            ? `Listening · Ares is ready`
            : effectiveState === 'thinking'
              ? `${selected.name} is thinking…`
              : effectiveState === 'speaking'
                ? `${selected.name} is speaking…`
                : '');

  const ambientLabel =
    waitingRuns.length > 0
      ? `${waitingRuns.length} item${waitingRuns.length === 1 ? '' : 's'} waiting on you`
      : latestImpulse?.summary
        ? latestImpulse.summary
        : runningRuns.length > 0
          ? `Ares · ${runningRuns.length} agent${runningRuns.length === 1 ? '' : 's'} working in background`
          : '';

  return (
    <section
      className="jg-avatar-slate" data-immersive={droidMode || undefined}
      aria-label="Avatar Home"
      data-character={selected.id}
      data-render-mode={renderMode}
      data-camera-required={String(AVATAR_CAMERA_REQUIRED)}
      data-state={effectiveState}
    >
      <header className="jg-avatar-slate-top">
        <button
          ref={pickerTriggerRef}
          type="button"
          className="jg-avatar-switcher-pill"
          aria-haspopup="dialog"
          aria-expanded={pickerOpen}
          onClick={() => setPickerOpen(true)}
        >
          {selected.portraitUrl ? (
            <img
              src={selected.portraitUrl}
              alt=""
              aria-hidden="true"
              className="jg-avatar-switcher-thumb"
            />
          ) : null}
          <span className="jg-si-badge" aria-label="Synthetic Intelligence">SI</span>
          <span className="jg-avatar-switcher-name">{selected.name}</span>
          <span className="jg-avatar-switcher-role">{selected.role}</span>
          <ChevronDown size={14} aria-hidden="true" className="jg-avatar-switcher-caret" />
        </button>

        <div className="jg-avatar-slate-top-actions">
          <button
            type="button"
            className="jg-avatar-mode-btn"
            aria-pressed={proactivity !== 'quiet'}
            title={`SI Proactivity: ${proactivity} (tap to cycle)`}
            aria-label={`SI Proactivity: ${proactivity}`}
            onClick={() => void handleCycleProactivity()}
          >
            <Bell size={15} aria-hidden="true" />
            <span className="jg-avatar-mode-label">
              {proactivity === 'quiet' ? 'Quiet' : proactivity === 'proactive' ? 'Proactive' : 'Balanced'}
            </span>
          </button>

          <button
            type="button"
            className="jg-avatar-mode-btn"
            aria-pressed={droidMode}
            title="Toggle Droid Face"
            aria-label="Toggle Droid Face"
            onClick={() => setDroidMode((prev) => !prev)}
          >
            <Bot size={15} aria-hidden="true" />
            <span className="jg-avatar-mode-label">Droid</span>
          </button>

          <button
            type="button"
            className="jg-avatar-mode-btn"
            title="Personalities and Faces"
            aria-label="Personalities and Faces"
            onClick={() => setProfilesOpen(true)}
          >
            <SlidersHorizontal size={15} aria-hidden="true" />
            <span className="jg-avatar-mode-label">Profiles</span>
          </button>

          <div className="jg-avatar-slate-status">
            <StatusRing
              state={effectiveState}
              duplex={voiceSnap.duplex}
              teammateId={selected.id === 'jaeger' ? null : selected.name}
            />
          </div>
        </div>
      </header>

      {droidMode && <div className="jg-exit-face">
        {voiceActive && <button type="button" disabled={busy && !voiceActive} onClick={() => void handleToggleTalk()}>Stop voice</button>}
        <button type="button" onClick={() => setDroidMode(false)}>Exit Droid Face</button>
      </div>}
      <div className="jg-avatar-slate-stage">
        {droidMode ? (
          <Suspense fallback={<ProceduralPresence character={selected} state={effectiveState} />}>
            <LazyStage
              look={characterToFace(undefined, selected.name)}
              mood={effectiveState === 'speaking' ? 'happy' : 'calm'}
              level={level}
              vowels={vowels}
              playing={playing}
              action={runtime?.avatarAction ?? null}
              affect={runtime?.avatarAffect ?? null}
              hud={runtime?.avatarHud ?? null}
              offline={runtime?.connection === 'offline'}
            />
          </Suspense>
        ) : vrmFace ? (
          <Vrm
            face={vrmFace}
            mood={audition ? 'joy' : effectiveState === 'off' ? 'neutral' : effectiveState}
            level={audition ? presenter.speaker.level : level}
            vowels={audition ? presenter.speaker.vowels : vowels}
            playing={audition ? presenter.speaker.current : playing}
            action={runtime?.avatarAction}
            affect={runtime?.avatarAffect}
            rehearsal={audition}
          />
        ) : renderMode === 'portrait' ? (
          <PortraitPresence character={selected} state={effectiveState} />
        ) : (
          <ProceduralPresence character={selected} state={effectiveState} />
        )}
      </div>

      <footer className="jg-avatar-slate-dock">
        {brief}
        {presenter.error && <p className="jg-avatar-caption" role="alert">{presenter.error}</p>}
        {ambientLabel ? (
          <button
            type="button"
            className="jg-si-ambient-pill"
            data-attention={waitingRuns.length > 0 || latestImpulse?.salience === 'urgent' ? 'true' : 'false'}
            onClick={() => {
              const target = latestImpulse?.target_tab || 'work';
              setLatestImpulse(null);
              if (target !== 'home') navigate?.(target);
            }}
          >
            <Sparkles size={13} aria-hidden="true" />
            <span>{ambientLabel}</span>
          </button>
        ) : null}

        {liveVoice.lastHeard && voiceActive ? (
          <p className="jg-avatar-heard">You: {liveVoice.lastHeard}</p>
        ) : null}

        {liveCaption ? (
          <p className="jg-avatar-caption" role="status" aria-live="polite">
            {liveCaption}
          </p>
        ) : null}

        <div className="jg-avatar-controls">
          {previewModel && gateway?.composer?.speak && (
            <button type="button" className="jg-avatar-mode-btn" disabled={runtime?.estop.active}
              aria-pressed={presenter.phase !== 'idle'} onClick={() => void presenter.toggle()}>
              {presenter.phase === 'idle' ? 'Preview presenter' : audition ? 'Stop preview' : 'Cancel preview'}
            </button>
          )}
          <button
            type="button"
            autoFocus={focusVoice} className="jg-avatar-talk-btn"
            data-active={voiceActive ? 'true' : 'false'}
            disabled={(busy && !voiceActive) || presenter.phase !== 'idle'}
            aria-pressed={voiceActive}
            onClick={() => void handleToggleTalk()}
          >
            {voiceActive ? (
              <>
                <Square size={15} aria-hidden="true" />
                <span>Stop</span>
              </>
            ) : (
              <>
                <Mic size={16} aria-hidden="true" />
                <span>Talk to {selected.name}</span>
              </>
            )}
          </button>

          {liveVoice.phase === 'speaking' ? (
            <button
              type="button"
              className="jg-avatar-interrupt-btn"
              onClick={() => liveVoice.interrupt()}
              aria-label="Interrupt response"
            >
              <VolumeX size={15} aria-hidden="true" />
              <span>Interrupt</span>
            </button>
          ) : null}
        </div>

        {renderMode === 'procedural' && !droidMode ? (
          <p className="jg-avatar-vrm-hint">
            SI Presence · Routed via Ares
          </p>
        ) : null}
      </footer>

      <CharacterPicker
        open={pickerOpen}
        characters={characters}
        selectedId={selected.id}
        onSelect={handleSelectCharacter}
        onClose={() => setPickerOpen(false)}
        triggerRef={pickerTriggerRef}
      />

      <CharacterProfilesDrawer
        open={profilesOpen}
        catalog={catalog}
        loading={catalogLoading}
        error={catalogError}
        onClose={() => setProfilesOpen(false)}
        onRefresh={loadCatalog}
        onOpenAgents={() => {
          setProfilesOpen(false);
          navigate?.('agents');
        }}
      />
    </section>
  );
}
