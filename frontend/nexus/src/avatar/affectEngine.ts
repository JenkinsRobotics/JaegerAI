// Industry-Leading Affective Psychology, FACS, Acting & Behavioral Rapport Engine.
//
// Synthesizes:
// 1. Russell/Mehrabian PAD continuous affect (valence, arousal, certainty) with asymmetric inertia
// 2. Paul Ekman FACS Action Units (AU1, AU2, AU4, AU5, AU6 Duchenne cheek/lid, AU12, AU14, AU15)
// 3. Disney/Pixar & neurobiology timing cascades (eyes lead head ~110 ms; eyes/brows lead mouth ~90 ms)
// 4. Stanislavski/Meisner acting objectives & Laban effort modulation (breathing cadence & spring feel)
// 5. Behavioral rapport & elicitation habits (eyebrow flash ~180 ms, cognitive-load gaze aversion ->
//    boundary blink + eye-contact lock on answer start, warm openness head tilt, calm co-regulation)
// 6. Per-character learned expression style profiles persisted locally (zero cloud dependency).

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
const damp = (cur: number, tgt: number, tau: number, dt: number) =>
  tau <= 0.001 ? tgt : cur + (tgt - cur) * (1 - Math.exp(-dt / tau));

export type ActingObjective =
  | 'idle'
  | 'greet'
  | 'listen_deeply'
  | 'deliberate'
  | 'empathize'
  | 'co_regulate'
  | 'celebrate'
  | 'playful'
  | 'reassure'
  | 'probe'
  | 'present_answer';

export interface AffectStimulus {
  valence?: number;
  arousal?: number;
  certainty?: number;
  objective?: ActingObjective | string;
  emotion?: string;
  eyebrow_flash?: boolean;
  micro_expression?: string;
  head_tilt?: number;
  nod?: boolean;
  eye_contact_lock?: boolean;
}

export interface CharacterAffectProfile {
  /** Overall amplitude of facial/head reactions (0.5 = poised Jarvis restraint, 1.15 = lively anime). */
  expressiveness: number;
  /** Baseline warmth offset in valence (-0.2 .. +0.35). */
  warmthBias: number;
  /** How strongly Duchenne AU6 lower-lid warmth couples with smiling (0.5 .. 1.0). */
  duchenneCoupling: number;
  /** How strongly head tilts during openness/empathy (0.4 .. 1.2). */
  opennessTilt: number;
  /** Micro-expression intensity (0.3 .. 1.0). */
  microIntensity: number;
}

export const DEFAULT_PROFILES: Record<string, CharacterAffectProfile> = {
  jaeger: {
    expressiveness: 0.78,
    warmthBias: 0.14,
    duchenneCoupling: 0.88,
    opennessTilt: 0.72,
    microIntensity: 0.65,
  },
  vita: {
    expressiveness: 1.05,
    warmthBias: 0.22,
    duchenneCoupling: 0.95,
    opennessTilt: 1.0,
    microIntensity: 0.9,
  },
  default: {
    expressiveness: 0.9,
    warmthBias: 0.16,
    duchenneCoupling: 0.9,
    opennessTilt: 0.85,
    microIntensity: 0.75,
  },
};

export interface FACSActionUnits {
  au1InnerBrowUp: number;   // empathy, wonder, concern
  au2OuterBrowUp: number;   // eyebrow flash, surprise, interest
  au4BrowLower: number;     // concentration, deep thinking, seriousness
  au5UpperLidUp: number;    // alertness, surprise
  au6CheekRaise: number;    // Duchenne smile authenticity (eyes smiling!)
  au12LipPull: number;      // smile (delayed ~90 ms after AU6!)
  au14Dimpler: number;      // subtle asymmetric wryness / playful smirk
  au15LipDepress: number;   // empathetic sadness / disappointment
}

export interface AffectModulation {
  valence: number;
  arousal: number;
  certainty: number;
  objective: ActingObjective;
  au: FACSActionUnits;
  /** Cascaded eye/gaze bias (eyes lead head by ~110 ms). */
  gazeBiasX: number;
  gazeBiasY: number;
  /** Delayed head follow-through bias (lags gaze naturally). */
  headYawBias: number;
  headPitchBias: number;
  headRollBias: number;
  leanBias: number;
  /** Direct brow & smile adjustments ready for Rig additive blending. */
  browLAdd: number;
  browRAdd: number;
  browTiltAdd: number;
  smileAdd: number;
  lowLidAdd: number;
  mouthXAdd: number;
  /** Breathing rate (rad/s) modulated by physiological arousal. */
  breathRate: number;
  /** Suppress spontaneous blinks during intense focus; trigger boundary blink on release. */
  blinkSuppression: number;
  requestBlink: boolean;
  requestNod: boolean;
}

const VALID_OBJECTIVES: ReadonlySet<string> = new Set([
  'idle', 'greet', 'listen_deeply', 'deliberate', 'empathize',
  'co_regulate', 'celebrate', 'playful', 'reassure', 'probe', 'present_answer',
]);

export function loadCharacterProfile(characterId: string): CharacterAffectProfile {
  const key = (characterId || 'default').toLowerCase();
  const base = DEFAULT_PROFILES[key] ?? DEFAULT_PROFILES.default;
  try {
    if (typeof localStorage !== 'undefined') {
      const raw = localStorage.getItem(`jaeger.avatar.affectProfile.${key}`);
      if (raw) {
        const parsed = JSON.parse(raw) as Partial<CharacterAffectProfile>;
        return {
          expressiveness: clamp(parsed.expressiveness ?? base.expressiveness, 0.35, 1.35),
          warmthBias: clamp(parsed.warmthBias ?? base.warmthBias, -0.2, 0.35),
          duchenneCoupling: clamp(parsed.duchenneCoupling ?? base.duchenneCoupling, 0.4, 1.0),
          opennessTilt: clamp(parsed.opennessTilt ?? base.opennessTilt, 0.25, 1.3),
          microIntensity: clamp(parsed.microIntensity ?? base.microIntensity, 0.2, 1.0),
        };
      }
    }
  } catch {
    // ignore storage errors in headless/SSR/Node tests
  }
  return { ...base };
}

export class AffectEngine {
  profile: CharacterAffectProfile;
  // Continuous PAD state (current & target)
  valence = 0.14;
  arousal = 0.26;
  certainty = 0.5;
  private tgtValence = 0.14;
  private tgtArousal = 0.26;
  private tgtCertainty = 0.5;

  objective: ActingObjective = 'idle';
  private objectiveHold = 0;

  // Temporal cascade buffers (eyes lead head ~110 ms; eyes/brows lead mouth ~90 ms)
  private gazeBiasX = 0;
  private gazeBiasY = 0;
  private headYawLag = 0;
  private headPitchLag = 0;
  private tiltTarget = 0;
  private tiltCurrent = 0;
  private eyeWarmthLag = 0;
  private mouthSmileLag = 0;

  // Short-lived behavioral rapport pulses
  private eyebrowFlashAge = 9;    // ~180 ms bell pulse when < 0.22 s
  private microKind = '';
  private microAge = 9;           // ~200 ms Ekman micro-expression flash
  private eyeLockUntil = 0;
  private pendingBlink = false;
  private pendingNod = false;
  private wasDeliberating = false;
  private t = 0;

  constructor(characterId = 'default', profile?: Partial<CharacterAffectProfile>) {
    this.profile = { ...loadCharacterProfile(characterId), ...(profile || {}) };
    this.valence = this.profile.warmthBias;
    this.tgtValence = this.profile.warmthBias;
  }

  /** Apply an external conversational/behavioral stimulus (from user input, reply, or perception). */
  applyStimulus(stim: AffectStimulus): void {
    const exp = this.profile.expressiveness;
    if (typeof stim.valence === 'number' && Number.isFinite(stim.valence)) {
      this.tgtValence = clamp(stim.valence * exp + this.profile.warmthBias * 0.4, -1, 1);
    }
    if (typeof stim.arousal === 'number' && Number.isFinite(stim.arousal)) {
      this.tgtArousal = clamp(stim.arousal, 0.08, 1);
    }
    if (typeof stim.certainty === 'number' && Number.isFinite(stim.certainty)) {
      this.tgtCertainty = clamp(stim.certainty, -1, 1);
    }
    if (stim.objective && VALID_OBJECTIVES.has(stim.objective)) {
      const nextObj = stim.objective as ActingObjective;
      if (this.wasDeliberating && (nextObj === 'present_answer' || nextObj === 'celebrate' || nextObj === 'reassure')) {
        // Cognitive-completion reflex: break out of thinking gaze aversion with a natural boundary blink + eye contact!
        this.pendingBlink = true;
        this.eyeLockUntil = this.t + 2.8;
      }
      this.objective = nextObj;
      this.objectiveHold = nextObj === 'deliberate' || nextObj === 'listen_deeply' ? 18 : 6.5;
      this.wasDeliberating = nextObj === 'deliberate' || nextObj === 'co_regulate';
    }
    if (typeof stim.head_tilt === 'number' && Number.isFinite(stim.head_tilt)) {
      this.tiltTarget = clamp(stim.head_tilt * this.profile.opennessTilt, -0.45, 0.45);
    }
    if (stim.eyebrow_flash) {
      this.eyebrowFlashAge = 0;
    }
    if (stim.micro_expression) {
      this.microKind = stim.micro_expression;
      this.microAge = 0;
    }
    if (stim.nod) {
      this.pendingNod = true;
    }
    if (stim.eye_contact_lock) {
      this.eyeLockUntil = Math.max(this.eyeLockUntil, this.t + 2.5);
    }
  }

  /** Sync with live agent activity mode so cognitive-load gaze aversion & completion reflex always fire. */
  syncMode(mode: 'idle' | 'thinking' | 'speaking' | 'listening'): void {
    if (mode === 'thinking') {
      if (!this.wasDeliberating) {
        this.wasDeliberating = true;
        if (this.objective === 'idle') {
          this.objective = 'deliberate';
          this.objectiveHold = 18;
        }
      }
      return;
    }
    if (this.wasDeliberating && (mode === 'speaking' || mode === 'idle')) {
      // Transitioning from thinking -> answering/done: trigger boundary blink + eye-contact lock!
      this.wasDeliberating = false;
      this.pendingBlink = true;
      this.eyeLockUntil = this.t + 2.4;
      if (this.objective === 'deliberate') {
        this.objective = mode === 'speaking' ? 'present_answer' : 'idle';
        this.objectiveHold = mode === 'speaking' ? 4.5 : 0;
      }
    }
    if (mode === 'listening' && this.objective !== 'listen_deeply') {
      this.objective = 'listen_deeply';
      this.objectiveHold = 6;
      this.tiltTarget = 0.18 * this.profile.opennessTilt;
      this.eyeLockUntil = this.t + 2.0;
    }
  }

  /** Advance continuous emotional physics, FACS Action Units, and human timing cascades. */
  step(dt: number): AffectModulation {
    const h = clamp(dt, 0, 0.05);
    this.t += h;
    this.eyebrowFlashAge += h;
    this.microAge += h;

    // 1. Asymmetric emotional inertia: decay targets slowly back to character baseline
    if (this.objectiveHold > 0) {
      this.objectiveHold -= h;
      if (this.objectiveHold <= 0 && this.objective !== 'idle') {
        this.objective = 'idle';
        this.tiltTarget = 0;
      }
    }
    if (this.objective === 'idle') {
      this.tgtValence = damp(this.tgtValence, this.profile.warmthBias, 7.0, h);
      this.tgtArousal = damp(this.tgtArousal, 0.25, 5.0, h);
      this.tgtCertainty = damp(this.tgtCertainty, 0.5, 6.0, h);
      this.tiltTarget = damp(this.tiltTarget, 0, 3.0, h);
    }

    // Fast rise on spikes, smooth lingering fall
    const vTau = Math.abs(this.tgtValence) > Math.abs(this.valence) ? 0.22 : 1.4;
    const aTau = this.tgtArousal > this.arousal ? 0.18 : 1.6;
    const cTau = 0.45;
    this.valence = damp(this.valence, this.tgtValence, vTau, h);
    this.arousal = damp(this.arousal, this.tgtArousal, aTau, h);
    this.certainty = damp(this.certainty, this.tgtCertainty, cTau, h);

    // 2. Short behavioral pulses: eyebrow flash (~180 ms) & Ekman micro-expression (~220 ms)
    const flash =
      this.eyebrowFlashAge < 0.22
        ? Math.sin((this.eyebrowFlashAge / 0.22) * Math.PI)
        : 0;
    const micro =
      this.microAge < 0.24
        ? Math.sin((this.microAge / 0.24) * Math.PI) * this.profile.microIntensity
        : 0;

    // 3. FACS Action Units derived from continuous PAD + Acting Objective
    const exp = this.profile.expressiveness;
    const posV = Math.max(0, this.valence);
    const negV = Math.max(0, -this.valence);
    const lowCert = Math.max(0, -this.certainty);

    const au1 = clamp(
      (this.objective === 'empathize' || this.objective === 'co_regulate' ? 0.42 : 0) +
        negV * 0.45 +
        lowCert * 0.25 +
        flash * 0.42 +
        (this.microKind === 'concern' || this.microKind === 'empathy' ? micro * 0.45 : 0),
      0,
      1,
    ) * exp;

    const au2 = clamp(
      flash * 0.58 +
        Math.max(0, this.arousal - 0.55) * 0.7 +
        (this.objective === 'probe' ? 0.28 : 0),
      0,
      1,
    ) * exp;

    const au4 = clamp(
      (this.objective === 'deliberate' ? 0.34 : 0) +
        (this.objective === 'co_regulate' ? 0.16 : 0) +
        (this.microKind === 'concern' ? micro * 0.28 : 0),
      0,
      1,
    ) * exp;

    const au5 = clamp(
      Math.max(0, this.arousal - 0.6) * 0.8 + (this.objective === 'listen_deeply' ? 0.14 : 0),
      0,
      1,
    ) * exp;

    // Duchenne authenticity cascade: eyes (AU6) lead mouth (AU12) by ~90 ms!
    const rawWarmth = clamp(posV * 0.95 + (this.objective === 'greet' || this.objective === 'celebrate' ? 0.25 : 0), 0, 1);
    this.eyeWarmthLag = damp(this.eyeWarmthLag, rawWarmth, 0.08, h);
    this.mouthSmileLag = damp(this.mouthSmileLag, this.eyeWarmthLag, 0.11, h);

    const au6 = clamp(this.eyeWarmthLag * this.profile.duchenneCoupling * exp, 0, 0.9);
    const au12 = clamp(this.mouthSmileLag * 0.82 * exp, 0, 0.85);
    const au14 = clamp((this.objective === 'playful' ? 0.48 : 0) * exp, 0, 0.6);
    const au15 = clamp((negV * 0.65 + (this.objective === 'empathize' ? 0.22 : 0)) * exp, 0, 0.75);

    // 4. Cognitive-load gaze aversion & eyes-lead-head (~110 ms) temporal cascade
    const eyeLocked = this.t < this.eyeLockUntil;
    let tgtGazeX = 0;
    let tgtGazeY = 0;
    if (!eyeLocked && this.objective === 'deliberate') {
      // Natural memory-retrieval gaze aversion (gently up and slightly sideways, drifting slowly)
      tgtGazeX = 0.26 * Math.sin(this.t * 0.45 + 0.8);
      tgtGazeY = 0.22 + 0.07 * Math.cos(this.t * 0.62);
    } else if (eyeLocked) {
      tgtGazeX = 0;
      tgtGazeY = 0.02;
    }

    // Fast eye snap (~70 ms), followed ~110 ms later by head follow-through (~190 ms)
    this.gazeBiasX = damp(this.gazeBiasX, tgtGazeX, 0.07, h);
    this.gazeBiasY = damp(this.gazeBiasY, tgtGazeY, 0.07, h);
    this.headYawLag = damp(this.headYawLag, this.gazeBiasX * 0.42, 0.18, h);
    this.headPitchLag = damp(this.headPitchLag, this.gazeBiasY * 0.32, 0.18, h);
    this.tiltCurrent = damp(this.tiltCurrent, this.tiltTarget, 0.28, h);

    // Ventral fronting / attentive lean (Navarro/Schafer friendship formula)
    const leanBias =
      this.objective === 'listen_deeply' || this.objective === 'empathize' || this.objective === 'reassure'
        ? 0.24 * exp
        : this.objective === 'co_regulate'
          ? 0.14 * exp
          : 0;

    // Physiological breathing cadence (arousal drives breath frequency: calm co-reg = slow deep breath)
    const breathRate = 1.25 + this.arousal * 0.95;

    // Blink suppression during intense listening / deliberation
    const blinkSuppression =
      this.objective === 'listen_deeply' || this.objective === 'co_regulate'
        ? 0.45
        : this.objective === 'deliberate'
          ? 0.25
          : 0;

    const requestBlink = this.pendingBlink;
    const requestNod = this.pendingNod;
    this.pendingBlink = false;
    this.pendingNod = false;

    return {
      valence: this.valence,
      arousal: this.arousal,
      certainty: this.certainty,
      objective: this.objective,
      au: {
        au1InnerBrowUp: au1,
        au2OuterBrowUp: au2,
        au4BrowLower: au4,
        au5UpperLidUp: au5,
        au6CheekRaise: au6,
        au12LipPull: au12,
        au14Dimpler: au14,
        au15LipDepress: au15,
      },
      gazeBiasX: this.gazeBiasX,
      gazeBiasY: this.gazeBiasY,
      headYawBias: this.headYawLag,
      headPitchBias: this.headPitchLag,
      headRollBias: this.tiltCurrent,
      leanBias,
      browLAdd: au1 * 0.24 + au2 * 0.34 - au4 * 0.22 + au14 * 0.16,
      browRAdd: au1 * 0.24 + au2 * 0.34 - au4 * 0.22 - au14 * 0.08,
      browTiltAdd: au1 * 0.36 - au4 * 0.34,
      smileAdd: au12 * 0.38 - au15 * 0.34,
      lowLidAdd: au6 * 0.45,
      mouthXAdd: au14 * 0.35,
      breathRate,
      blinkSuppression,
      requestBlink,
      requestNod,
    };
  }
}
