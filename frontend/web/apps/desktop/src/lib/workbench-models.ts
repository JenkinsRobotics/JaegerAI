import { type GatewayApi, WorkbenchRequestError } from './workbench-backend'

type Model = {
  id: string
  provider?: string
  label?: string
  context_window?: number
  is_cloud?: boolean
  available?: boolean
  chat_capable?: boolean
}

type ModelCatalog = { active?: string; models?: Model[] }

export function modelProvider(id: string, item?: Model) {
  if (item?.provider) return item.provider
  if (id.endsWith(':cloud') || id.endsWith('-cloud')) return 'ollama_cloud'
  const provider = id.split(':', 1)[0]
  return ['openai', 'anthropic', 'openrouter', 'gemini', 'xai', 'deepseek', 'omlx', 'mlx', 'gguf'].includes(provider) ? provider : 'ollama'
}

// The Gateway's /v1/models/select always changes the lead, regardless of profile.
export function guardLeadModel(...profiles: unknown[]) {
  if (profiles.some(profile => profile && profile !== 'default')) {
    throw new WorkbenchRequestError('Open Activity → Specialist models to change this worker’s model.', 400)
  }
}

const labels: Record<string, string> = {
  ollama: 'Ollama', ollama_local: 'Ollama Local', ollama_cloud: 'Ollama Cloud',
  omlx: 'oMLX', omlx_local: 'oMLX Local', mlx: 'MLX', gguf: 'GGUF', openai: 'OpenAI', anthropic: 'Anthropic',
  openrouter: 'OpenRouter', gemini: 'Gemini'
}

export async function modelCatalog(api: GatewayApi, signal?: AbortSignal) {
  const catalog = await api<ModelCatalog>('/v1/models', 'GET', undefined, signal)
  const entries = catalog.models ?? []
  const groups = new Map<string, Model[]>()
  for (const item of entries) {
    if (!item.id) continue
    const slug = modelProvider(item.id, item)
    const group = groups.get(slug) ?? []
    if (!group.some(existing => existing.id === item.id)) group.push(item)
    groups.set(slug, group)
  }
  return { active: catalog.active, entries, providers: Array.from(groups, ([slug, models]) => ({
    slug,
    name: labels[slug] ?? slug,
    source: ['ollama', 'ollama_local', 'omlx', 'omlx_local', 'mlx', 'gguf'].includes(slug) ? 'local' : 'configured',
    models
  })) }
}

export async function modelOptions(api: GatewayApi, selected?: string | null, profile?: string | null) {
  const [catalog, roster] = await Promise.all([
    modelCatalog(api),
    !selected && profile && profile !== 'default'
      ? api<{ bots: { bot_id: string; model_override?: string }[] }>('/v1/bots')
      : undefined
  ])
  const active = selected || roster?.bots?.find(bot => bot.bot_id === profile)?.model_override || catalog.active || ''
  const provider = modelProvider(active, catalog.entries.find(item => item.id === active))
  return {
    model: active,
    provider,
    providers: catalog.providers.map(({ models, ...group }) => ({
      ...group,
      is_current: group.slug === provider,
      models: models.map(item => item.id),
      // The Jaeger session adapter can switch models but does not yet expose
      // per-session effort or speed controls through config.set.
      capabilities: Object.fromEntries(models.map(item => [item.id, {
        reasoning: false, fast: false, ...(item.context_window ? { context_window: item.context_window } : {})
      }]))
    }))
  }
}
