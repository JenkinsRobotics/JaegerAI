/** Typed AbortSignal-aware API helpers for Grok Bot Waves 1–3 Gateway endpoints. */

export type SyncBadge = {
  chat_id: string;
  latest_rev: number;
  read_rev: number;
  waiting: number;
  unread: number;
  dot: "amber" | "white" | "none";
};

export type RoomItem = {
  room_id: string;
  slug: string;
  name: string;
  kind: "group" | "channel";
  description: string;
  working_folder: string;
  shared_instructions: string;
  members: string[];
  lead_bot_id: string;
  auto_route: boolean;
  max_rounds: number;
  max_replies: number;
  pinned: boolean;
  updated_at: number;
  badge?: SyncBadge;
};

export type RoomMessage = {
  entry_id: string;
  room_id: string;
  author: string;
  author_kind: "user" | "bot" | "system";
  content: string;
  reply_to_id: string;
  reply_to_preview: string;
  reactions: Record<string, string[]>;
  round_num: number;
  created_at: number;
};

export type LivePage = {
  page_id: string;
  slug: string;
  title: string;
  bot_id: string;
  format: "markdown" | "html";
  content: string;
  summary: string;
  version: number;
  pinned: boolean;
  created_at: number;
  updated_at: number;
};

export type BotRoutine = {
  routine_id: string;
  bot_id: string;
  name: string;
  instruction: string;
  trigger_type: "cron" | "interval" | "webhook" | "event";
  cron_expr: string;
  interval_s: number | null;
  deliver_to?: string;
  folder: string;
  enabled: boolean;
  progress_note: string;
  next_run_at: number | null;
  last_run_at: number | null;
  last_status: string;
};

export type FollowUpItem = {
  follow_up_id: string;
  bot_id: string;
  room_id: string;
  note: string;
  due_at: number;
  chain: number;
  status: string;
};

export type AcpAgentInfo = {
  agent_id: string;
  display_name: string;
  binary: string;
  provider_key: string;
  install_hint: string;
  available: boolean;
  executable: string;
  version: string;
};

export type ProviderRestEntry = {
  provider_key: string;
  reason: string;
  streak: number;
  until: number;
};

export type BotProfile = {
  bot_id: string;
  name: string;
  role: string;
  specialty?: string;
  instructions?: string;
  model_override?: string;
  backend?: "jaeger_loop" | "acp" | string;
  acp_agent?: string;
  use_worktree?: boolean;
  enabled?: boolean;
  approval_level?: string;
  is_chief?: boolean;
  presence?: string;
  status_line?: string;
};

export type ModelOption = {
  id: string;
  label: string;
  provider?: string;
};

export type BotMessageResponse = {
  ok: boolean;
  dispatched?: boolean;
  backend?: string;
  hop_chain?: string[];
  reply?: string;
  exchange?: { exchange_id: string; status: string; hops: number; hop_chain?: string[] };
  error?: string;
};

async function req<T>(
  path: string,
  options?: { method?: string; body?: unknown; signal?: AbortSignal },
): Promise<T> {
  const method = options?.method || (options?.body !== undefined ? "POST" : "GET");
  const init: RequestInit = { method, signal: options?.signal };
  if (options?.body !== undefined) {
    init.headers = { "Content-Type": "application/json", "X-Jaeger-Request": "1" };
    init.body = JSON.stringify(options.body);
  }
  const resp = await fetch(path, init);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `Request failed (${resp.status})`);
  }
  return data as T;
}

export const teamApi = {
  listRooms: (signal?: AbortSignal) => req<{ ok: boolean; rooms: RoomItem[] }>("/v1/rooms", { signal }),
  createRoom: (body: { name: string; kind: "group" | "channel"; members: string[]; description?: string; lead_bot_id?: string }) =>
    req<{ ok: boolean; room: RoomItem }>("/v1/rooms", { method: "POST", body }),
  listRoomMessages: (roomId: string, signal?: AbortSignal) =>
    req<{ ok: boolean; room: RoomItem; messages: RoomMessage[] }>(`/v1/rooms/${encodeURIComponent(roomId)}/messages`, { signal }),
  postRoomMessage: (roomId: string, body: { text: string; reply_to_id?: string; async_turn?: boolean }) =>
    req<{ ok: boolean; user_message?: RoomMessage }>(`/v1/rooms/${encodeURIComponent(roomId)}/messages`, { method: "POST", body }),
  toggleReaction: (roomId: string, entryId: string, emoji: string) =>
    req<{ ok: boolean; message: RoomMessage }>(
      `/v1/rooms/${encodeURIComponent(roomId)}/messages/${encodeURIComponent(entryId)}/reactions`,
      { method: "POST", body: { emoji, actor: "owner" } },
    ),
  importTeamPack: (markdown: string) =>
    req<{ ok: boolean; pack_name: string; bots: string[]; rooms: RoomItem[] }>("/v1/team-packs/import", {
      method: "POST",
      body: { markdown },
    }),
  exportTeamPack: (signal?: AbortSignal) => req<{ ok: boolean; markdown: string }>("/v1/team-packs/export", { signal }),
  markRead: (chatId: string) => req<{ ok: boolean; badge: SyncBadge }>("/v1/sync/read", { method: "POST", body: { chat_id: chatId } }),
  listBadges: (signal?: AbortSignal) => req<{ ok: boolean; rev: number; badges: Record<string, SyncBadge> }>("/v1/sync/badges", { signal }),

  listPages: (signal?: AbortSignal) => req<{ ok: boolean; pages: LivePage[] }>("/v1/pages", { signal }),
  upsertPage: (body: { title: string; content: string; slug?: string; format?: "markdown" | "html"; summary?: string; pinned?: boolean }) =>
    req<{ ok: boolean; page: LivePage }>("/v1/pages", { method: "POST", body }),
  deletePage: (slug: string) => req<{ ok: boolean }>(`/v1/pages/${encodeURIComponent(slug)}`, { method: "DELETE" }),
  listPageRevisions: (slug: string, signal?: AbortSignal) =>
    req<{ ok: boolean; revisions: Array<{ version: number; updated_by: string; created_at: number; bytes: number }> }>(
      `/v1/pages/${encodeURIComponent(slug)}/revisions`,
      { signal },
    ),

  listRoutines: (signal?: AbortSignal) => req<{ ok: boolean; routines: BotRoutine[] }>("/v1/routines", { signal }),
  saveRoutine: (body: { bot_id: string; name: string; instruction: string; trigger_type: string; cron_expr?: string; interval_s?: number; deliver_to?: string }) =>
    req<{ ok: boolean; routine: BotRoutine }>("/v1/routines", { method: "POST", body }),
  toggleRoutine: (routineId: string, enabled: boolean) =>
    req<{ ok: boolean; routine: BotRoutine }>(`/v1/routines/${encodeURIComponent(routineId)}`, { method: "PATCH", body: { enabled } }),
  runRoutineNow: (routineId: string) =>
    req<{ ok: boolean; agent_id?: string }>(`/v1/routines/${encodeURIComponent(routineId)}/run`, { method: "POST", body: {} }),
  saveProgress: (routineId: string, botId: string, content: string) =>
    req<{ ok: boolean }>(`/v1/routines/${encodeURIComponent(routineId)}/progress`, {
      method: "PUT",
      body: { bot_id: botId, content },
    }),
  listFollowUps: (signal?: AbortSignal) => req<{ ok: boolean; follow_ups: FollowUpItem[] }>("/v1/follow-ups", { signal }),
  cancelFollowUp: (id: string) =>
    req<{ ok: boolean }>(`/v1/follow-ups/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} }),
  listAcpAgents: (signal?: AbortSignal) => req<{ ok: boolean; agents: AcpAgentInfo[] }>("/v1/acp/agents", { signal }),
  discoverAcpAgents: () => req<{ ok: boolean; agents: AcpAgentInfo[] }>("/v1/acp/discover", { method: "POST", body: {} }),
  listProviderRests: (signal?: AbortSignal) => req<{ ok: boolean; rests: ProviderRestEntry[] }>("/v1/models/rests", { signal }),
  listBots: (includeDisabled = true, signal?: AbortSignal) =>
    req<{ ok: boolean; bots: BotProfile[] }>(`/v1/bots${includeDisabled ? "?include_disabled=1" : ""}`, { signal }),
  saveBot: (body: {
    bot_id?: string;
    name: string;
    specialty: string;
    instructions?: string;
    model_override?: string;
    backend?: "jaeger_loop" | "acp";
    acp_agent?: string;
    use_worktree?: boolean;
    enabled?: boolean;
    approval_level?: string;
  }) => req<{ ok: boolean; bot: BotProfile }>("/v1/bots", { method: "POST", body }),
  deleteBot: (botId: string) =>
    req<{ ok: boolean; deleted?: boolean }>(`/v1/bots/${encodeURIComponent(botId)}`, { method: "DELETE" }),
  listModels: (signal?: AbortSignal) =>
    req<{
      ok?: boolean;
      models?: Array<{ id?: string; name?: string; label?: string; provider?: string }>;
      omlx_models?: Array<{ id?: string; name?: string; label?: string; provider?: string }>;
    }>("/v1/models", { signal }),
  sendBotMessage: (body: {
    source_bot_id?: string;
    target_bot_id: string;
    text: string;
    max_hops?: number;
    wait?: boolean;
  }) => req<BotMessageResponse>("/v1/bots/message", { method: "POST", body }),
};
