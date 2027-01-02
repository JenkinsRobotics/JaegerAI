// Unified Avatar Performance Driver — shared by ALL avatar renderers (2D Flat/Visor, 3D VRM, 2D Portrait).
// Decouples character performance (PAD affect, Ekman FACS Action Units, human timing cascades,
// behavioral rapport habits, gestures, blinking, saccades, cursor look-at, 5-vowel lip-sync)
// from visual skin/rendering so EVERY avatar behaves with authentic human psychology.
import { AffectEngine, type AffectModulation, type AffectStimulus } from './avatar/affectEngine.ts';
import { EMOTIONS, Rig } from './vrm/rig.js';
import { sampleTrack } from './vrm/voice.js';
import type { LiveVowels, Playing } from './voice.ts';

const LOOKAHEAD = 0.05;
type Cues = { emph: { t: number; s: number }[]; pauses: number[] };

export type AvatarAction = { id: number; move?: string; gesture?: string; emotion?: string; clip?: string; pose?: { yaw: number; pitch: number; roll: number } };
export type AvatarAffectEvent = AffectStimulus & { id: number };

export interface AvatarDriverInput {
  mood: string;
  playing: Playing | null;
  level: number;
  vowels?: LiveVowels | null;
  action: AvatarAction | null;
  affect?: AvatarAffectEvent | null;
}

/** Normalized per-frame performance vector emitted by the shared Rig for every avatar design. */
export interface AvatarRigFrame {
  emotion: string;
  moodAge: number;
  mode: string;
  reaction: { name: string; age: number } | null;
  lipAA: number;
  lipEE: number;
  lipIH: number;
  lipOH: number;
  lipOU: number;
  lidL: number;
  lidR: number;
  blinkL: number;
  blinkR: number;
  browL: number;
  browR: number;
  tilt: number;
  gazeX: number;
  gazeY: number;
  jaw: number;
  wide: number;
  round: number;
  teeth: number;
  smile: number;
  mouthX: number;
  yaw: number;
  pitch: number;
  roll: number;
  lean: number;
  crouch: number;
  lift: number;
  breath: number;
  energy: number;
  blush: number;
  glow: number;
  sparkle: number;
  tear: number;
  low: number;
  tintR: number;
  tintG: number;
  tintB: number;
  affect?: AffectModulation | null;
}

export class AvatarPerformanceDriver {
  readonly rig = new Rig();
  readonly affectEngine: AffectEngine;
  private directedUntil = 0;
  private seenActionId = 0;
  private seenAffectId = 0;
  private said = { id: -1, iE: 0, iP: 0 };

  constructor(characterId = 'default') {
    this.affectEngine = new AffectEngine(characterId);
  }

  lookAt(nx: number, ny: number): void {
    this.rig.look(nx, ny);
  }

  resetPerformance(lastActionId = 0): void {
    this.seenActionId = lastActionId;
    this.said = { id: -1, iE: 0, iP: 0 };
    this.directedUntil = 0;
    this.rig.stopMove();
    this.rig.gestures = [];
    this.rig.speechAccent = 0;
    this.rig.nextAccent = 0;
    this.rig.phrase = 0;
  }

  releaseLook(): void {
    this.rig.releaseLook();
  }

  step(input: AvatarDriverInput, dt: number): AvatarRigFrame {
    const { rig } = this;
    const { mood, playing, level, action, affect } = input;

    if (affect && affect.id !== this.seenAffectId) {
      this.seenAffectId = affect.id;
      this.affectEngine.applyStimulus(affect);
    }

    rig.directedPose = action?.pose ?? null;
    if (action && action.id !== this.seenActionId) {
      this.seenActionId = action.id;
      if (action.emotion && Object.hasOwn(EMOTIONS, action.emotion)) {
        rig.setEmotion(action.emotion);
        this.directedUntil = rig.t + (['surprised', 'scared'].includes(action.emotion) ? 1.2 : 4.5);
      }
      if (action.move) rig.move(action.move);
      if (action.gesture) rig.gesture(action.gesture);
    }

    const emotion = mood === 'happy' || mood === 'warm' ? 'joy'
      : mood === 'focused' || mood === 'working' ? 'thinking'
      : Object.hasOwn(EMOTIONS, mood) && mood !== 'listening' ? mood : 'neutral';
    if (rig.t >= this.directedUntil && rig.emotion !== emotion) rig.setEmotion(emotion);
    if (mood === 'listening') rig.listen();
    const liveV = input.vowels && input.vowels.energy > 0.03 ? input.vowels : null;
    const activeMode: 'idle' | 'thinking' | 'speaking' | 'listening' =
      playing || liveV || level > 0.03
        ? 'speaking'
        : mood === 'listening'
          ? 'listening'
          : mood === 'thinking'
            ? 'thinking'
            : 'idle';
    rig.mode = activeMode === 'listening' ? 'idle' : activeMode;
    this.affectEngine.syncMode(activeMode);
    rig.affect = this.affectEngine.step(dt);

    if (playing) {
      const tr = playing.track as unknown as Cues;
      const at = playing.t + LOOKAHEAD;
      if (playing.id !== this.said.id) this.said = { id: playing.id, iE: 0, iP: 0 };
      rig.voice = sampleTrack(playing.track, at);
      rig.liveVowels = rig.voice?.vowels || !rig.voice?.energy ? null : liveV;
      rig.rms = 0;
      while (this.said.iE < tr.emph.length && tr.emph[this.said.iE].t <= at + 0.03) {
        rig.emphasis(tr.emph[this.said.iE++].s);
      }
      while (this.said.iP < tr.pauses.length && tr.pauses[this.said.iP] <= playing.t) {
        rig.blink();
        this.said.iP++;
      }
    } else {
      rig.voice = null;
      rig.liveVowels = liveV;
      rig.rms = Math.min(1, Math.max(0, liveV ? liveV.energy : level * 5.5));
    }

    const frame = rig.tick(dt) as unknown as AvatarRigFrame;
    frame.affect = rig.affect as AffectModulation | null;
    return frame;
  }
}
