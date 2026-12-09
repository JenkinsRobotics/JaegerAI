export type DroidLiveEvent = { title: string; detail: string; ts: number };

export type DroidStatusPayload = {
  awake?: boolean;
  sleeping?: boolean;
  camera?: string;
  estop_latched?: boolean;
  estop_active?: boolean;
  pose?: { pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean };
};

export type WatchStatusPayload = {
  audio_streams?: {
    media_segments_buffered?: number;
    room_bleed_suppressed?: number;
    latest_media_preview?: string;
  };
  world_audiovisual_count?: number;
};

export type PersonRecord = {
  person_id: string;
  name: string;
  role: string;
  face_samples?: number;
  notes?: string;
};

export type CalibrationPayload = {
  owner_name?: string;
  ai_name?: string;
  voice_engine?: string;
  voice_id?: string;
  calibrated?: boolean;
  calibration?: {
    architecture_mode?: string;
    social_style?: string;
    candor?: string;
    autonomy_posture?: string;
    bond_notes?: string;
  };
};

export type CalibrationForm = {
  owner_name: string;
  ai_name: string;
  voice_engine: string;
  voice_id: string;
  architecture_mode: string;
  social_style: string;
  candor: string;
  autonomy_posture: string;
};

export type SafetyStatus = {
  estop_engaged?: boolean;
  estop_reason?: string;
  armed?: boolean;
  boot_id?: string;
  arm_epoch?: number;
  persisted?: boolean;
  watchdog?: { running?: boolean; tripped?: boolean; timeout_s?: number };
};

export type PowerState = {
  tier?: string;
  source?: string;
  telemetry_known?: boolean;
  percent?: number | null;
  estimated_runtime_min?: number | null;
  stale?: boolean;
};

export type DeviceManifest = {
  device_count?: number;
  ready_count?: number;
  profile?: { profile_name?: string; chassis_class?: string };
  manifest?: { devices?: Array<{ device_id: string; kind: string; label: string; status: string; simulated?: boolean }> };
};

export type HiveState = {
  identity?: { node_id?: string; display_name?: string };
  active_peer_count?: number;
  outbox_count?: number;
  inbox_count?: number;
};

export type ModState = {
  preset?: string;
  presets?: Array<{ id: string; label: string; description: string }>;
  modules?: Record<string, { id: string; kind: string; label: string; description: string; enabled: boolean }>;
};

export type DeckState = {
  droid_awake?: boolean;
  eyes_mode?: string;
  screen_input_enabled?: boolean;
  host_duplex_running?: boolean;
  live_vision_running?: boolean;
  watch_live?: { running?: boolean };
  headlights?: { lit?: boolean; enabled?: boolean };
  autonomy?: { score?: number; level?: number; label?: string; mind_mode?: string; active_senses?: number };
  approvals?: { pending_count?: number; items?: Array<{ id: string; tool_name: string; prompt: string }> };
  audio_output?: { default_name?: string; short_label?: string; is_internal?: boolean };
  native_deck?: { hid?: { connected?: boolean } };
};
