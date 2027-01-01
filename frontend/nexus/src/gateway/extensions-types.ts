export type PluginSettingFieldType = 'boolean' | 'number' | 'enum' | 'json' | 'string';

export type PluginSettingField = {
  key: string;
  type: PluginSettingFieldType;
  label: string;
  description: string;
  default?: unknown;
  value?: unknown;
  choices?: string[];
};

export type InstalledPlugin = {
  ownerPage?: string;
  id: string;
  key: string;
  name: string;
  title: string;
  version: string;
  description: string;
  author: string;
  category: string;
  tags: string[];
  entry: string | null;
  source: string;
  installed: boolean;
  enabled: boolean;
  loaded: boolean;
  healthy: boolean | null;
  error: string;
  hooks: string[];
  tools: string[];
  config: Record<string, unknown>;
  settings_schema: PluginSettingField[];
  installed_at: string;
  updated_at: string;
};

export type InstalledPluginsResult = {
  plugins: InstalledPlugin[];
  pluginsDir: string;
};

export type SystemModuleEntry = {
  id: string;
  kind: 'input' | 'interface' | 'capability' | string;
  label: string;
  description: string;
  enabled: boolean;
  requires_hardware: boolean;
  tier: number;
  available?: boolean;
  running?: boolean;
  reason?: string;
};

export type SystemModulePreset = {
  id: string;
  label: string;
  description: string;
};

export type SystemModulesSnapshot = {
  preset: string;
  updated_at: number;
  presets: SystemModulePreset[];
  modules: SystemModuleEntry[];
};

export type CatalogPluginEntry = {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  category: string;
  tags: string[];
  hooks: string[];
  tools: string[];
  installed: boolean;
  enabled: boolean;
  featured: boolean;
};

export type PluginHookTestResult = {
  hook: string;
  results: Array<{ plugin_id: string; result: unknown }>;
  errors: Array<{ plugin_id: string; error: string }>;
};

export type OpenAIResponseUsage = {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
};

export type OpenAIResponseRecord = {
  id: string;
  object: string;
  created_at: number;
  status: string;
  model: string;
  session_id: string;
  previous_response_id: string | null;
  output_text: string;
  usage: OpenAIResponseUsage;
  error: { code: string; message: string } | null;
  metadata: Record<string, unknown>;
};

export type OpenAIResponseCreateInput = {
  input: string;
  model?: string;
  instructions?: string;
  session_id?: string;
  previous_response_id?: string;
  store?: boolean;
  metadata?: Record<string, unknown>;
};

export type GatewayRunRecord = {
  run_id: string;
  request_id: string;
  session_id: string;
  status: string;
  prompt: string;
  created_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  error: string;
  result: Record<string, unknown>;
};

export type GatewayRunSubmitInput = {
  prompt?: string;
  input?: string;
  instructions?: string;
  session_id?: string;
  wait?: boolean;
  multitask_strategy?: 'enqueue' | 'interrupt' | 'reject';
  request_id?: string;
};

export type GatewayRunCancelResult = {
  ok: boolean;
  run_id: string;
  session_id: string;
  cancelled: boolean;
  scope: string;
  status: string;
};


export type WebPushVapidKey = {
  public_key: string;
  subject: string;
  created_at: number;
};

export type WebPushSubscription = {
  subscription_id: string;
  endpoint_origin: string;
  device_label: string;
  user_agent: string;
  categories: string[];
  enabled: boolean;
  has_keys: boolean;
  created_at: number;
  updated_at: number;
  last_sent_at: number | null;
  last_error: string;
  failure_count: number;
};

export type WebPushSubscriptionCreateInput = {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
  device_label?: string;
  user_agent?: string;
  categories?: string[];
  enabled?: boolean;
};

export type WebPushSubscriptionPatchInput = {
  device_label?: string;
  categories?: string[];
  enabled?: boolean;
};

export type WebPushDelivery = {
  delivery_id: string;
  subscription_id: string;
  category: string;
  title: string;
  body: string;
  status: string;
  http_status: number | null;
  error: string;
  created_at: number;
};

export type WebPushSendInput = {
  title: string;
  body?: string;
  category?: string;
  url?: string;
  tag?: string;
  urgency?: 'very-low' | 'low' | 'normal' | 'high';
  ttl_seconds?: number;
  subscription_id?: string;
  dry_run?: boolean;
  data?: Record<string, unknown>;
};

export type WebPushSendResult = {
  targeted: number;
  sent: number;
  failed: number;
  expired: number;
  dry_run: boolean;
  deliveries: Array<{
    delivery_id: string;
    subscription_id: string;
    status: string;
    http_status: number | null;
    error: string;
  }>;
};

export type InboundWakeRecord = {
  wake_id: string;
  source: string;
  title: string;
  body: string;
  priority: string;
  session_id: string | null;
  run_id: string | null;
  metadata: Record<string, unknown>;
  status: string;
  push_sent_count: number;
  created_at: number;
};

export type InboundWakeCreateInput = {
  source?: string;
  title: string;
  body?: string;
  priority?: 'low' | 'normal' | 'high' | 'urgent';
  session_id?: string;
  metadata?: Record<string, unknown>;
  trigger_run?: boolean;
  notify_push?: boolean;
  dry_run?: boolean;
};

export type InboundWakeCreateResult = {
  wake: InboundWakeRecord;
  push: WebPushSendResult | null;
};

export type WebPushStatusSnapshot = {
  vapid_public_key: string;
  subject: string;
  vapid_created_at: number;
  subscription_count: number;
  enabled_count: number;
  supported_categories: string[];
  recent_deliveries: WebPushDelivery[];
  recent_wakes: InboundWakeRecord[];
};
