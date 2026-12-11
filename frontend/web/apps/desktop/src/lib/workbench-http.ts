import { type Fields, type GatewayApi, jsonResponse, stringField, unsupported, WorkbenchRequestError } from './workbench-backend'
import type { WorkbenchChat } from './workbench-chat'
import type { ExtensionState } from './jaeger-gateway-contract.generated'
import { modelOptions, modelProvider } from './workbench-models'
import { defaultProfile, messageRows, sessionRow } from './workbench-sessions'

type Health = { ok: boolean; version?: string; workspace?: string; pid?: number; model?: string }
type Identity = { ai_name?: string; personality?: string; mission?: string }
type Bot = { bot_id: string; name: string; model_override?: string; enabled?: boolean }
type Routine = { job_id: string; prompt: string; status: string; due_at: number }
const jobsPath = '/v1/sessions/sess_jaeger_chat/jobs'
const settingsKey = 'jaeger.workbench.ui-preferences'

const pathId = (part: string) => encodeURIComponent(decodeURIComponent(part))

function savePreferences(method: string, body: Fields) {
  const current = JSON.parse(localStorage.getItem(settingsKey) || '{"revision":0,"values":{}}') as {
    revision: number; values: Record<string, string | null>
  }
  if (method !== 'GET') {
    const values = (body.values ?? body.patch ?? {}) as Fields
    for (const [key, value] of Object.entries(values)) {
      if (key.length <= 160 && !['__proto__', 'prototype', 'constructor'].includes(key) && (typeof value === 'string' || value === null)) {
        current.values[key] = value
      }
    }
    current.revision += 1
    localStorage.setItem(settingsKey, JSON.stringify(current))
  }
  return { exists: true, ...current, generation: 'jaeger-browser' }
}

export class WorkbenchHttp {
  constructor(private readonly api: GatewayApi, private readonly chat: WorkbenchChat) {}

  health() { return this.api<Health>('/health') }

  private async profiles() {
    const [identity, bots, health] = await Promise.all([
      this.api<{ identity: Identity }>('/v1/identity'),
      this.api<{ bots: Bot[] }>('/v1/bots'), this.health()
    ])
    const profiles = [{
      name: defaultProfile, display_name: identity.identity.ai_name || 'Jaeger', is_default: true,
      model: health.model || '', path: health.workspace || '', provider: modelProvider(health.model || ''),
      has_env: true, skill_count: 0, approval_mode: 'smart', reasoning_effort: '',
      soul: [identity.identity.personality, identity.identity.mission].filter(Boolean).join('\n\n')
    }]
    for (const bot of bots.bots ?? []) {
      profiles.push({ ...profiles[0], name: bot.bot_id, display_name: bot.name, is_default: false,
        model: bot.model_override || profiles[0].model, soul: '' })
    }
    return profiles
  }

  private async catalog() {
    const { extensions } = await this.api<{ extensions: ExtensionState[] }>('/v1/extensions')
    return extensions.map(item => ({
      name: item.label, identifier: item.id, description: item.description, overview: item.description,
      tier: 'official', category: 'productivity', categoryLabel: 'Jaeger add-ons', maintainer: 'JaegerAI',
      capabilities: { providesTools: item.tools ?? [] }, available: item.installed, enabled: item.enabled,
      repo: 'https://github.com/JenkinsRobotics/JaegerAI'
    }))
  }

  private async jobs(method: string, body: Fields) {
    if (method === 'POST') {
      const prompt = stringField(body.prompt ?? body.message)
      const dueAt = body.due_at ?? body.next_run_at ?? body.run_at
      const due = typeof dueAt === 'string' ? Date.parse(dueAt) / 1000 : dueAt
      if (!prompt || typeof due !== 'number' || !Number.isFinite(due)) {
        throw new WorkbenchRequestError('Choose a prompt and a scheduled run time.', 400)
      }
      return this.api(jobsPath, 'POST', { prompt, due_at: due })
    }
    if (method !== 'GET') return unsupported('Editing this routine')
    const { jobs } = await this.api<{ jobs: Routine[] }>(jobsPath)
    return { jobs: jobs.map(job => ({ ...job, id: job.job_id, name: job.prompt, enabled: job.status === 'pending',
      next_run_at: new Date(job.due_at * 1000).toISOString() })) }
  }

  async rpc(method: string, params: Fields): Promise<unknown> {
    switch (method) {
      case 'config.get': {
        const routing = await this.api<{ routing: { primary?: string; reasoning_effort?: string } }>('/v1/models/routing')
        return { key: params.key, value: params.key === 'model' ? routing.routing.primary : params.key === 'reasoning' ? routing.routing.reasoning_effort : null }
      }
      case 'setup.status':
      case 'setup.runtime_check': {
        const health = await this.health()
        return { ok: health.ok, ready: health.ok, provider_configured: Boolean(health.model), model: health.model,
          inference_provider: modelProvider(health.model || ''), other_providers: true }
      }
      case 'onboarding.state': return { needed: false, completed: true, status: 'done' }
      case 'billing.state':
      case 'subscription.state': return { logged_in: false, available: false }
      case 'free_tier.status': return { available: false, enabled: false, notice_pending: false }
      case 'system.resources': return (await this.api<{ resources: Fields }>('/v1/system/resources')).resources
      case 'mcp.servers.list':
      case 'mcp.servers.status': return this.api('/v1/mcp/servers')
      case 'connectors.catalog':
      case 'connectors.list': return { connectors: [], available: false }
      case 'connectors.accounts': return { accounts: [] }
      case 'cron.manage': return this.jobs(params.action === 'list' ? 'GET' : params.action === 'create' ? 'POST' : 'PATCH', params)
      case 'plugins.catalog.lookup': return { plugins: await this.catalog() }
      case 'plugins.manage': {
        if (params.action !== 'list') return unsupported('Installing or changing agent plug-ins')
        const { extensions } = await this.api<{ extensions: ExtensionState[] }>('/v1/extensions')
        return { plugins: extensions.filter(item => item.installed).map(item => ({
          key: item.id, name: item.label, description: item.description, version: '',
          source: 'bundled', status: item.enabled ? 'enabled' : 'disabled'
        })) }
      }
      case 'display.status': return { running: false, available: false }
      case 'slash.complete': return { candidates: [] }
      case 'session.control.read': return unsupported('Session goals and loops')
      case 'goal.get':
      case 'session.goal.get': return { goal: null }
      case 'account.status': return { logged_in: false, available: false }
      case 'auth.status': return { authenticated: (await this.health()).ok, logged_in: false }
      default: return unsupported(method)
    }
  }

  async handle(request: Request, url: URL): Promise<Response> {
    const path = url.pathname
    const method = request.method
    const read = method === 'GET'
    const body = read || !request.body ? {} : await request.json().catch(() => ({})) as Fields
    const payload = await this.route(path, url.searchParams, method, body)
    return jsonResponse(payload)
  }

  private async route(path: string, query: URLSearchParams, method: string, body: Fields): Promise<unknown> {
    const read = method === 'GET'
    if (path === '/api/ui-preferences') return savePreferences(method, body)
    if (['/api/webapp/socket-ticket', '/api/webapp/window-ticket'].includes(path) && method === 'POST') {
      return { ticket: 'same-origin-gateway' }
    }
    if (path === '/api/health' && read) return this.health()
    if (path === '/api/status' && read) {
      const health = await this.health()
      return { ...health, gateway_pid: health.pid, gateway_running: health.ok, gateway_state: health.ok ? 'running' : 'stopped',
        gateway_health_url: `${location.origin}/health`, fs_rename: false, real_browser_profile: false, gateway_shared_with: [defaultProfile] }
    }
    if (path === '/api/auth/me' && read) {
      await this.api('/v1/identity')
      return { authenticated: true }
    }
    if (path === '/api/gateway-connections' && read) return {
      primary: 'local', lastUsed: 'local', launchMode: 'local',
      connections: [{ id: 'local', kind: 'local', label: 'This device', url: location.origin, authMode: 'none' }]
    }
    if (path === '/api/profiles') {
      if (read) return { profiles: await this.profiles(), active: defaultProfile }
      if (method === 'POST') {
        const name = stringField(body.display_name ?? body.name)?.trim()
        if (!name) throw new WorkbenchRequestError('Enter an agent name.', 400)
        const botId = name.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-|-$/g, '')
        if (!botId || botId === defaultProfile) throw new WorkbenchRequestError('Choose a different agent name.', 400)
        if ((await this.profiles()).some(profile => profile.name === botId)) throw new WorkbenchRequestError('An agent with that name already exists.', 409)
        await this.api('/v1/bots', 'POST', { bot_id: botId, name })
        return { ok: true, name: botId }
      }
    }
    if (path === '/api/profiles/active' && read) return { active: defaultProfile, profile: defaultProfile }
    if (path === '/api/profiles/sessions/sidebar' && read) {
      const profile = query.get('recents_profile')
      const sessions = !profile || ['all', defaultProfile].includes(profile) ? await this.chat.list() : []
      const excluded = new Set(query.get('recents_exclude')?.split(','))
      const recents = sessions.filter(item => !excluded.has(item.source))
      const limit = Math.min(300, Math.max(1, Number(query.get('recents_limit')) || 100))
      return { recents: { sessions: recents.slice(0, limit), total: recents.length, limit, offset: 0,
        profile_totals: { default: recents.length } },
        cron: { sessions: [], total: 0 }, messaging: { sessions: [], total: 0 } }
    }
    if (['/api/profiles/sessions', '/api/sessions'].includes(path) && read) {
      const profile = query.get('profile')
      const sessions = !profile || ['all', defaultProfile].includes(profile) ? await this.chat.list(query.get('include_archived') === 'true') : []
      return { sessions, total: sessions.length, limit: 300, offset: 0, profile_totals: { default: sessions.length } }
    }
    if (path === '/api/profiles/sessions/pull-requests' && read) return { pull_requests: {} }
    if (path === '/api/sessions/owner-backfill' && method === 'POST') return { ok: true, stamped: 0 }
    const profileRoute = path.match(/^\/api\/profiles\/([^/]+)(\/soul)?$/)
    if (profileRoute && read) {
      const profile = (await this.profiles()).find(item => item.name === decodeURIComponent(profileRoute[1]))
      if (!profile) throw new WorkbenchRequestError('Agent not found.', 404)
      return profileRoute[2] ? { content: profile.soul, soul: profile.soul } : { ...profile, profile }
    }
    const session = path.match(/^\/api\/sessions\/([^/]+)(\/messages)?$/)
    if (session && read) {
      const snapshot = await this.chat.snapshot(decodeURIComponent(session[1]))
      const messages = messageRows(snapshot.messages)
      return session[2] ? { session_id: snapshot.handle.session_id, messages, total: messages.length, has_more: false }
        : sessionRow(snapshot.handle, snapshot)
    }
    if (session && method === 'DELETE' && !session[2]) return this.api(`/v1/sessions/${pathId(session[1])}`, 'DELETE')
    if (path === '/api/model/options' && read) return modelOptions(this.api)
    if (path === '/api/model/info' && read) {
      const { model, provider } = await modelOptions(this.api)
      return { model, provider }
    }
    if (path === '/api/model/set' && method === 'POST') return this.api('/v1/models/select', 'POST', { model: body.model })
    if (path === '/api/config' && read) {
      const { routing } = await this.api<{ routing: Fields }>('/v1/models/routing')
      return { model: { default: routing.primary, provider: modelProvider(stringField(routing.primary) || '') },
        reasoning: { effort: routing.reasoning_effort }, display: { in_app_tips: false, in_app_tours: false } }
    }
    if (path === '/api/config/defaults' && read) return {}
    if (path === '/api/config/schema' && read) return { category_order: [], fields: {} }
    if (path === '/api/config/issues' && read) return { issues: [] }
    if (path === '/api/env' && read) return {}
    if (path === '/api/fs/default-cwd' && read) return { cwd: (await this.health()).workspace || '' }
    if (path === '/api/mcp/servers' && read) return this.api('/v1/mcp/servers')
    if (path === '/api/mcp/servers' && method === 'POST') return this.api('/v1/mcp/servers', 'POST', body)
    if (path === '/api/skills' && read) return this.api('/v1/skills')
    if (path === '/api/catalog/plugins.json' && read) return this.catalog()
    if (path === '/api/catalog/skills.json' && read) return []
    if (path === '/api/cron/jobs') {
      const result = await this.jobs(method, body)
      return read ? (result as { jobs: unknown[] }).jobs : result
    }
    if (path === '/api/messaging/platforms' && read) {
      const data = await this.api<{ channels?: { configured_adapters?: string[] } }>('/v1/channels/status')
      const platforms = (data.channels?.configured_adapters ?? []).filter(id => id !== 'local_log')
      return { platforms: platforms.map(name => ({ name, platform: name, enabled: true })) }
    }
    if (path === '/api/actions/active' && read) return { actions: [] }
    if (path === '/api/providers/oauth' && read) return { providers: [] }
    if (path.startsWith('/api/providers/oauth/')) return unsupported('Jaeger account sign-in and payments')
    if (path === '/api/audio/voice-live/status' && read) return { active: false, available: false }
    if (path === '/api/git/status' && read) return null
    if (path === '/api/git/github-pr' && read) return { pr: null }
    if (['/api/git/branches', '/api/git/base-branches'].includes(path) && read) return { branches: [] }
    if (path === '/api/git/worktrees' && read) return { worktrees: [] }
    return unsupported(path.startsWith('/api/git/') ? 'Git review' : path.startsWith('/api/fs/') ? 'Workspace browsing' : path)
  }
}
