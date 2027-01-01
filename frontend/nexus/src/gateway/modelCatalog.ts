import type { ModelInfo, RoutingInfo } from './conversation-types.ts';
import { isRecord, text } from './wire-values.ts';

const TRANSLATED = new Set(['primary', 'fallback', 'primary_pinned']);

/** `routing_cfg.to_dict()` (`jaeger_models/hybrid_routing.py`) -> the contract's `RoutingInfo`. */
export function toRoutingInfo(body: unknown): RoutingInfo {
  const b = isRecord(body) ? body : {};
  const routing = isRecord(b.routing) ? b.routing : {};
  const sessionModel = text(routing.session_model, text(b.session_model));
  const info: RoutingInfo = {
    primary: sessionModel || text(routing.agent_model) || text(routing.primary, text(b.active)),
    fallback: text(routing.fallback),
    primaryPinned: typeof routing.primary_pinned === 'boolean' ? routing.primary_pinned : b.primary_pinned === true,
  };
  // The translated slots are not repeated under their wire names.
  for (const [key, value] of Object.entries(routing)) {
    if (!TRANSLATED.has(key)) info[key] = value;
  }
  return info;
}

/** One `models[]` entry of `GET /v1/models` -> the contract's `ModelInfo`. */
export function toModelInfo(entry: unknown): ModelInfo | null {
  if (!isRecord(entry)) return null;
  const id = text(entry.id) || text(entry.name);
  if (!id) return null;
  const model: ModelInfo = { id, label: text(entry.label, text(entry.name, id)) };
  const provider = text(entry.provider);
  if (provider) model.provider = provider;
  const route=entry.connection_info;
  if(isRecord(route)&&route.room_eligible===true&&entry.available===true&&entry.chat_capable===true) model.roomCompany=text(route.company);
  if(text(entry.provider_label)) model.providerLabel=text(entry.provider_label);
  const u=entry.provider_usage;
  if(isRecord(u)&&typeof u.remaining_percent==='number'&&u.remaining_percent>=0&&u.remaining_percent<=100){
    model.usage={remaining_percent:u.remaining_percent};
    if(text(u.resets_at)) model.usage.resets_at=text(u.resets_at);
    if(typeof u.five_hour_remaining_percent==='number'&&u.five_hour_remaining_percent>=0&&u.five_hour_remaining_percent<=100){
      model.usage.five_hour_remaining_percent=u.five_hour_remaining_percent;
    }
    if(typeof u.weekly_remaining_percent==='number'&&u.weekly_remaining_percent>=0&&u.weekly_remaining_percent<=100){
      model.usage.weekly_remaining_percent=u.weekly_remaining_percent;
    }
  }
  const c=entry.capabilities;
  const strings=(v:unknown)=>Array.isArray(v)?v.filter((s):s is string=>typeof s==='string'):undefined;
  if(isRecord(c))model.capabilities={fast:c.fast===true,reasoning_efforts:strings(c.reasoning_efforts),service_tiers:strings(c.service_tiers),context_tokens:typeof c.context_tokens==='number'?c.context_tokens:undefined};
  const o=entry.options;
  if(isRecord(o))model.options={effort:text(o.effort),fast:o.fast===true,service_tier:text(o.service_tier),extended_context:o.extended_context===true};
  const scores=entry.scores;
  if(isRecord(scores))model.scores={coding:typeof scores.coding==='number'?scores.coding:undefined,everyday:typeof scores.everyday==='number'?scores.everyday:undefined};
  if (typeof entry.is_cloud === 'boolean') model.isCloud = entry.is_cloud;
  if (entry.available === false) model.available = false;
  if (entry.chat_capable === false) model.chatCapable = false;
  return model;
}


const connections: Record<string,string> = {
  codex: 'OpenAI · Codex', grok: 'xAI · Grok CLI',
  'agy-gemini': 'Google · Antigravity', 'agy-claude': 'Anthropic · Antigravity',
  gemini: 'Google · Gemini API', 'google-ai-ultra': 'Google AI Ultra · Gemini OAuth',
  'gemini-cli': 'Google · Gemini CLI', openai: 'OpenAI · API', anthropic: 'Anthropic · API',
  ollama_local: 'Ollama · Local', omlx_local: 'oMLX · Local',
};

export function providerName(m: Pick<ModelInfo,'provider'|'providerLabel'>): string {
  return connections[m.provider || ''] || m.providerLabel || m.provider || 'Other';
}

export function modelTitle(m: ModelInfo) {
  return m.provider || m.providerLabel ? providerName(m) + ' · ' + m.label : m.label;
}

export function selectable(m: ModelInfo) {
  return m.available !== false && m.chatCapable !== false;
}

/** The whole route ID is persisted. Equal names on different connections are distinct. */
export function catalog(rows: unknown[]): ModelInfo[] {
  const unique = new Map<string,ModelInfo>();
  for (const raw of rows) {
    const m = toModelInfo(raw);
    if (!m || m.chatCapable === false || !m.id.trim()) continue;
    m.id = m.id.trim();
    if (m.provider === 'google-ai-ultra' || m.id.startsWith('google-ai-ultra:')) {
      if (!isRecord(raw) || raw.auth_method !== 'google_ai_plan' || raw.available !== true ||
          raw.chat_capable !== true || m.provider !== 'google-ai-ultra' || !m.id.startsWith('google-ai-ultra:')) continue;
    }
    m.label = m.label.trim() || m.id;
    if (m.provider === 'agy-gemini' && /^orchestrator\b/i.test(m.label)) m.label = 'Gemini ' + m.label;
    const prev = unique.get(m.id);
    if (!prev || (!selectable(prev) && selectable(m))) unique.set(m.id, m);
  }
  return [...unique.values()];
}
