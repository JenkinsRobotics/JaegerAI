// Canonical runtime types shared across shell, workbench, chat, voice, and avatar panels.
// Replaces legacy imports from agent.ts so presentation modules never depend on v1 transport code.

import type { AvatarAffectEvent } from '../avatarDriver.ts';
import type { PillBotHudOverlay } from '../face/pillbot.ts';
import type { VoicePhase } from '../voiceConversation.ts';

export type ConnectionStatus = 'connected' | 'connecting' | 'offline' | 'local';

export type AvatarCategory = 'core' | 'vrm' | 'living';

export type Face = {
  id: string;
  name: string;
  kind: 'flat' | 'vrm' | 'image' | 'video';
  category?: AvatarCategory;
  adapter?: string;
  style?: Record<string, unknown>;
  card?: string;
  video?: string;
  model?: string;
  voice?: string;
};

export type CameraPose = {
  pan?: number;
  tilt?: number;
  zoom?: number;
};

export type CameraState = {
  action?: string;
  awake?: boolean | null;
  sleeping?: boolean;
  camera?: string;
  estopLatched?: boolean;
  tracking?: boolean;
  scanning?: boolean;
  liveVision?: boolean;
  pose?: CameraPose;
  ts: number;
};

export type VisionObservation = {
  label: string;
  frameId?: number;
  question?: string;
  ts: number;
};

export type AvatarAction = {
  id: number;
  move?: string;
  gesture?: string;
  emotion?: string;
  clip?: string;
};

export type SeenActivity = {
  id: number;
  at: string;
  kind: string;
  text: string;
};

export type EStopSnapshot = {
  active: boolean;
  reason?: string;
  updatedAt?: number;
};

export type RuntimeSnapshot = {
  activePage: string;
  previousPage: string;
  activeSessionId: string | null;
  connection: ConnectionStatus;
  estop: EStopSnapshot;
  pendingApprovals: number;
  // Media, Voice & Avatar state (survives panel mount/unmount/move)
  mood: string;
  avatarAction: AvatarAction | null;
  avatarAffect: AvatarAffectEvent | null;
  avatarHud: PillBotHudOverlay | null;
  cameraState: CameraState | null;
  visionObs: VisionObservation | null;
  liveVoice: boolean;
  voicePhase: VoicePhase;
  voiceMuted: boolean;
  voiceLevel: number;
  voiceError: string;
  micActive: boolean;
  // Shared cross-panel state
  browserUrl: string | null;
  browserRequestSeq: number;
  revealPath: { path: string; seq: number } | null;
  activity: SeenActivity[];
  // Extension health isolation
  failedExtensions: Record<string, string>;
};
