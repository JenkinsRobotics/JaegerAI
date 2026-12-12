import { approvalConfig } from './workbench-approvals'
import { savePreferences } from './workbench-preferences'
import { type Fields, type GatewayApi, jsonResponse, stringField, unsupported, WorkbenchRequestError } from './workbench-backend'
import type { WorkbenchChat } from './workbench-chat'
import { workspaceRequest } from './workbench-workspace'
import { routineRequest, routineRpc } from './workbench-routines'
import type { ExtensionState } from './jaeger-gateway-contract.generated'
import { guardLeadModel, modelOptions, modelProvider } from './workbench-models'
import { recentActivity } from './workbench-diagnostics'
import { workbenchSetup } from './workbench-setup'
import { historyRequest } from './workbench-history'
import { defaultProfile } from './workbench-sessions'

type Health = { ok: boolean; version?: string; workspace?: string; pid?: number; model?: string }
type Identity = { ai_name?: string; personality?: string; mission?: string }
type Bot = { bot_id: string; name: string; model_override?: string; enabled?: boolean }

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
      has_env: true, skill_count: 0, reasoning_effort: '',
      soul: [identity.identity.personality, identity.identity.mission].filter(Boolean).join('\n\n')
    }]
    for (const bot of bots.bots ?? []) {
      profiles.push({ ...profiles[0], name: bot.bot_id, display_name: bot.name, is_default: false,
        model: bot.model_override || profiles[0].model,
        provider: bot.model_override ? modelProvider(bot.model_override) : profiles[0].provider, soul: '' })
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

  async rpc(method: string, params: Fields): Promise<unknown> {
    switch (method) {
      case 'config.get': {
        if (params.key === 'approvals.mode') return approvalConfig(this.api, params)
        const routing = await this.api<{ routing: { primary?: string; reasoning_effort?: string } }>('/v1/models/routing')
        return { key: params.key, value: params.key === 'model' ? routing.routing.primary : params.key === 'reasoning' ? routing.routing.reasoning_effort : null }
      }
      case 'setup.status':
      case 'setup.runtime_check':
      case 'setup.models':
      case 'setup.verify_model':
      case 'setup.wake':
      case 'onboarding.set_run':
      case 'onboarding.state': return workbenchSetup(this.api, method, params)
      case 'billing.state':
      case 'subscription.state': return { logged_in: false, available: false }
      case 'free_tier.status': return { available: false, enabled: false, notice_pending: false }
      case 'system.resources': return (await this.api<{ resources: Fields }>('/v1/system/resources')).resources
      case 'mcp.servers.list':
      case 'mcp.servers.status': return this.api('/v1/mcp/servers')
      case 'connectors.catalog':
      case 'connectors.list': return { connectors: [], available: false }
      case 'connectors.accounts': return { accounts: [] }
      case 'cron.manage': return routineRpc(this.api, params)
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
    if (method === 'POST' && (path === '/api/chat/file-upload' || path === '/api/chat/image-upload')) {
      try {
        return jsonResponse(await this.chat.uploads.upload(request, path === '/api/chat/image-upload'))
      } catch (error) {
        if (!(error instanceof WorkbenchRequestError)) throw error
        return jsonResponse({ error: error.message, detail: error.message }, error.status)
      }
    }
    if (read && path === '/api/fs/read-data-url') {
      const preview = this.chat.uploads.preview(url.searchParams.get('path') || '')
      if (preview) return jsonResponse(preview)
    }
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
    if (path === '/api/logs' && read) return recentActivity(this.api, query)
    if (path === '/api/health' && read) return this.health()
    if (path === '/api/status' && read) {
      const [health, { bots }] = await Promise.all([this.health(), this.api<{ bots: Bot[] }>('/v1/bots')])
      return { ...health, gateway_pid: health.pid, gateway_running: health.ok, gateway_state: health.ok ? 'running' : 'stopped',
        gateway_health_url: `${location.origin}/health`, fs_rename: false, real_browser_profile: false,
        gateway_shared_with: (bots ?? []).filter(bot => bot.enabled !== false).map(bot => bot.bot_id) }
    }
    if (path === '/api/auth/me' && read) {
      await this.api('/v1/identity')
      return { authenticated: true }
    }
    if (path === '/api/desktop-plugins/root' && read) return { root: null }
    if (path === '/api/tools/terminal/backends' && read) return this.api('/v1/workspace/terminal/backends')
    if (path === '/api/tools/toolsets' && read) {
      if ((query.get('profile') || defaultProfile) !== defaultProfile) return []
      const { tools } = await this.api<{ tools: { name: string; source?: string }[] }>('/v1/tools')
      const groups = new Map<string, string[]>()
      for (const tool of tools) {
        const source = tool.source || 'jaeger'
        const names = groups.get(source) || []
        names.push(tool.name)
        groups.set(source, names)
      }
      return Array.from(groups, ([name, tools]) => ({
        name, label: name, tools, description: 'Available through the Gateway', configured: true, enabled: true
      }))
    }
    if (path === '/api/gateway-connections/last-used' && method === 'POST') {
      if (body.id !== 'local') return unsupported('Switching remote gateways')
      return { registry: await this.route('/api/gateway-connections', query, 'GET', {}) }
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
    if (path === '/api/profiles/active' && read) return { active: defaultProfile, current: defaultProfile, profile: defaultProfile }
    if (path.startsWith('/api/sessions') || path.startsWith('/api/profiles/sessions')) {
      const history = await historyRequest(this.chat, path, query, method, body)
      if (history !== undefined) return history
    }
    if (path === '/api/profiles/sessions/pull-requests' && read) return { pull_requests: {} }
    if (path === '/api/sessions/owner-backfill' && method === 'POST') return { ok: true, stamped: 0 }
    const profileRoute = path.match(/^\/api\/profiles\/([^/]+)(\/soul)?$/)
    if (profileRoute && read) {
      const profile = (await this.profiles()).find(item => item.name === decodeURIComponent(profileRoute[1]))
      if (!profile) throw new WorkbenchRequestError('Agent not found.', 404)
      return profileRoute[2] ? { content: profile.soul, soul: profile.soul } : { ...profile, profile }
    }
    if ((path === '/api/model/options' || path === '/api/model/info') && read) {
      const options = await modelOptions(this.api, null, query.get('profile'))
      return path === '/api/model/options' ? options : { model: options.model, provider: options.provider }
    }
    if (path === '/api/model/set' && method === 'POST') {
      guardLeadModel(query.get('profile'), body.profile, body.agent_id)
      if (body.scope && body.scope !== 'main') return unsupported('Changing this model assignment')
      return this.api('/v1/models/select', 'POST', { model: body.model })
    }
    if (path === '/api/config' && read) {
      const { routing } = await this.api<{ routing: Fields }>('/v1/models/routing')
      return { model: { default: routing.primary, provider: modelProvider(stringField(routing.primary) || '') },
        reasoning: { effort: routing.reasoning_effort }, display: { in_app_tips: false, in_app_tours: false } }
    }
    if (path === '/api/config/defaults' && read) return {}
    if (path === '/api/config/schema' && read) return { category_order: [], fields: {} }
    if (path === '/api/config/issues' && read) return { issues: [] }
    if (path === '/api/env' && read) return {}
    if (path === '/api/mcp/servers' && read) return this.api('/v1/mcp/servers')
    if (path === '/api/mcp/servers' && method === 'POST') return this.api('/v1/mcp/servers', 'POST', body)
    if (path === '/api/skills' && read) return this.api('/v1/skills')
    if (path === '/api/catalog/plugins.json' && read) return this.catalog()
    if (path === '/api/catalog/skills.json' && read) return []
    if (path.startsWith('/api/cron/')) return routineRequest(this.api, this.chat, path, query, method, body)
    if (path === '/api/messaging/platforms' && read) {
      const data = await this.api<{ channels?: { configured_adapters?: string[] } }>('/v1/channels/status')
      const platforms = (data.channels?.configured_adapters ?? []).filter(id => id !== 'local_log')
      return { platforms: platforms.map(name => ({ name, platform: name, enabled: true })) }
    }
    if (path === '/api/actions/active' && read) return { actions: [] }
    if (path === '/api/providers/oauth' && read) return { providers: [] }
    if (path.startsWith('/api/providers/oauth/')) return unsupported('Jaeger account sign-in and payments')
    if (path === '/api/audio/voice-live/status' && read) return { active: false, available: false }
    if (path === '/api/chat/workspaces' || path.startsWith('/api/git/') || path.startsWith('/api/fs/')) {
      return workspaceRequest(this.api, path, query, method)
    }
    return unsupported(path)
  }
}
