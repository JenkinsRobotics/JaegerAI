// Full-screen, calm, single-character Avatar Home slate (Workstream H Design).
// Default Home experience — never gated behind a switch, requires zero camera permission,
// and works with camera, live-vision, and people-recognition modules OFF.

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { ChevronDown, Mic, Square } from 'lucide-react';
import type { Gateway } from '../gateway/types.ts';
import type { Face } from '../agent.ts';
import { Vrm } from '../Vrm.tsx';
import { StatusRing } from '../voice/StatusRing.tsx';
import { voiceSessionStore, type VoiceSessionStore } from '../voice/voiceSessionStore.ts';
import type { VoiceState } from '../voice/voiceSessionClient.ts';
import {
  listLocalPortraitCharacters,
  setAvatarLoopCharacter,
  startAvatarLoop,
  stopAvatarLoop,
  subscribeAvatarLoopEvents,
  type AvatarLoopEvent,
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
import { CharacterPicker } from './CharacterPicker.tsx';
import './avatar-home.css';

export interface AvatarSlateProps {
  gateway?: Gateway;
  navigate?: (id: string) => void;
  characters?: readonly AvatarManifestCharacter[];
  initialCharacterId?: string;
  voiceStore?: VoiceSessionStore;
}

const EMPTY_PLAYING = () => null;
const ZERO_LEVEL = () => 0;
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
  characters: propCharacters,
  initialCharacterId,
  voiceStore = voiceSessionStore,
}: AvatarSlateProps) {
  const [localPortraits, setLocalPortraits] = useState<Awaited<ReturnType<typeof listLocalPortraitCharacters>>>([]);

  useEffect(() => {
    if (propCharacters && propCharacters.length > 0) return;
    let active = true;
    void listLocalPortraitCharacters().then((items) => {
      if (active && items.length > 0) setLocalPortraits(items);
    });
    return () => {
      active = false;
    };
  }, [propCharacters]);

  const characters = useMemo(() => {
    if (propCharacters && propCharacters.length > 0) return propCharacters;
    return mergeLocalPortraitCharacters(getBundledCharacters(), localPortraits);
  }, [propCharacters, localPortraits]);

  const [selectedId, setSelectedId] = useState<string>(() => {
    const preferred = initialCharacterId ?? readStoredCharacterId();
    if (preferred) return preferred;
    return resolveDefaultCharacter(getBundledCharacters()).id;
  });
  const [pickerOpen, setPickerOpen] = useState(false);
  const [loopId, setLoopId] = useState<string | null>(null);
  const [loopStateOverride, setLoopStateOverride] = useState<VoiceState | null>(null);
  const [caption, setCaption] = useState<string>('');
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

  const effectiveState: VoiceState = voiceSnap.active
    ? (loopStateOverride ?? voiceSnap.state)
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

  const stopLoopResources = useCallback(
    async (activeLoopId: string | null) => {
      unsubscribeEventsRef.current?.();
      unsubscribeEventsRef.current = null;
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
      unsubscribeEventsRef.current?.();
      unsubscribeEventsRef.current = null;
    };
  }, []);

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

  const handleToggleTalk = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    try {
      if (voiceSnap.active) {
        await stopLoopResources(loopId);
        await voiceStore.close();
        setCaption('');
        return;
      }

      const session = await voiceStore.openDoor('composer');
      if (session && selected.id !== 'jaeger') {
        void voiceStore.addressTeammate(selected.id).catch(() => undefined);
      }

      const started = await startAvatarLoop({
        characterId: selected.id,
        voiceSessionId: session?.voice_session_id,
      });

      if (started.ok && started.data.loop_id) {
        const nextLoopId = started.data.loop_id;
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
      setBusy(false);
    }
  }, [busy, handleLoopEvent, loopId, selected.id, stopLoopResources, voiceSnap.active, voiceStore]);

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
    caption ||
    (effectiveState === 'listening'
      ? `Listening to you for ${selected.name}…`
      : effectiveState === 'thinking'
        ? `${selected.name} is thinking…`
        : effectiveState === 'speaking'
          ? `${selected.name} is speaking…`
          : effectiveState === 'working'
            ? 'Working in the background…'
            : '');

  return (
    <section
      className="jg-avatar-slate"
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
          <span className="jg-avatar-switcher-name">{selected.name}</span>
          <span className="jg-avatar-switcher-role">{selected.role}</span>
          <ChevronDown size={14} aria-hidden="true" className="jg-avatar-switcher-caret" />
        </button>

        <div className="jg-avatar-slate-status">
          <StatusRing
            state={effectiveState}
            duplex={voiceSnap.duplex}
            teammateId={selected.id === 'jaeger' ? null : selected.name}
          />
        </div>
      </header>

      <div className="jg-avatar-slate-stage">
        {vrmFace ? (
          <Vrm
            face={vrmFace}
            mood={effectiveState === 'speaking' ? 'happy' : 'calm'}
            level={ZERO_LEVEL}
            playing={EMPTY_PLAYING}
          />
        ) : renderMode === 'portrait' ? (
          <PortraitPresence character={selected} state={effectiveState} />
        ) : (
          <ProceduralPresence character={selected} state={effectiveState} />
        )}
      </div>

      <footer className="jg-avatar-slate-dock">
        {liveCaption ? (
          <p className="jg-avatar-caption" role="status" aria-live="polite">
            {liveCaption}
          </p>
        ) : null}

        <div className="jg-avatar-controls">
          <button
            type="button"
            className="jg-avatar-talk-btn"
            data-active={voiceSnap.active ? 'true' : 'false'}
            disabled={busy}
            aria-pressed={voiceSnap.active}
            onClick={() => void handleToggleTalk()}
          >
            {voiceSnap.active ? (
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
        </div>

        {renderMode === 'procedural' ? (
          <p className="jg-avatar-vrm-hint">
            Procedural presence active · Choose a 2D character or add a VRM model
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
    </section>
  );
}
