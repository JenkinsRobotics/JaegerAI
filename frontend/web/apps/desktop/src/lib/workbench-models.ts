import type { GatewayApi } from './workbench-backend'

type Model = { id: string; provider?: string; label?: string; context_window?: number; is_cloud?: boolean }

type ModelCatalog = { active?: string; models?: Model[] }

export function modelProvider(id: string, item?: Model) {
  if (item?.provider) return item.provider
  if (id.endsWith(':cloud') || id.endsWith('-cloud')) return 'ollama_cloud'
  const provider = id.split(':', 1)[0]
  return ['openai', 'anthropic', 'openrouter', 'gemini', 'omlx', 'mlx', 'gguf'].includes(provider) ? provider : 'ollama'
}

const labels: Record<string, string> = {
  ollama: 'Ollama', ollama_local: 'Ollama Local', ollama_cloud: 'Ollama Cloud',
  omlx: 'oMLX', mlx: 'MLX', gguf: 'GGUF', openai: 'OpenAI', anthropic: 'Anthropic',
  openrouter: 'OpenRouter', gemini: 'Gemini'
}

export async function modelOptions(api: GatewayApi, selected?: string | null) {
  const catalog = await api<ModelCatalog>('/v1/models')
  const active = selected || catalog.active || ''
  const entries = catalog.models ?? []
  const provider = modelProvider(active, entries.find(item => item.id === active))
  const groups = new Map<string, Model[]>()
  for (const item of entries) {
    if (!item.id) continue
    const slug = modelProvider(item.id, item)
    const group = groups.get(slug) ?? []
    if (!group.some(existing => existing.id === item.id)) group.push(item)
    groups.set(slug, group)
  }
  return {
    model: active,
    provider,
    providers: Array.from(groups, ([slug, models]) => ({
      slug,
      name: labels[slug] ?? slug,
      is_current: slug === provider,
      source: ['ollama', 'ollama_local', 'omlx', 'mlx', 'gguf'].includes(slug) ? 'local' : 'configured',
      models: models.map(item => item.id),
      capabilities: Object.fromEntries(models.flatMap(item => item.context_window ? [[item.id, { context_window: item.context_window }]] : []))
    }))
  }
}
