import { type Fields, type GatewayApi, WorkbenchRequestError } from './workbench-backend'
import { modelProvider } from './workbench-models'

export type SetupModel = {
  id: string
  provider?: string
  provider_label?: string
  is_cloud?: boolean
  available?: boolean
  chat_capable?: boolean
  recommended?: boolean
}

type Catalog = { default_configured?: boolean; active?: string; models: SetupModel[]; candidate_check?: boolean }
type WakeState = { first_wake: number | null; revision: number }
type Check = {
  mode: string
  routes: { model_id: string; verified: boolean; status?: string; provider?: string; reason?: string }[]
  reply?: string
}

const failures: Record<string, string> = {
  empty_response: 'The model returned an empty reply.',
  served_model_mismatch: 'The provider served a different model.',
  served_model_unreported: 'The provider did not identify the model that replied.',
  missing_credentials: 'The provider needs credentials.',
  live_probe_unavailable: 'This engine cannot verify replies yet. Choose an Ollama, oMLX or configured provider model.',
  transport_unavailable: 'The local model engine is unavailable.'
}

/** Read the Gateway's catalog on each decision. A fallback name in /health does not prove availability. */
export async function workbenchSetup(api: GatewayApi, method: string, params: Fields) {
  const catalog = await api<Catalog>(method === 'setup.models' ? '/v1/models?refresh=1' : '/v1/models')
  const models = catalog.models.filter(item => item.id && item.chat_capable !== false && item.available !== false)
  const active = models.find(item => item.id === catalog.active)
  const ready = Boolean(active) && catalog.default_configured !== false
  // Personal activity may sleep later. Only the Gateway's first wake marks initial setup complete.
  if (method === 'setup.wake' || method === 'setup.models' || method.startsWith('onboarding.')) {
    const state = await api<WakeState>('/v1/awake')
    const initiated = typeof state.first_wake === 'number' && state.first_wake > 0
    if (method === 'setup.models') {
      return { models, initiated, readyToWake: ready && !initiated ? active?.id : undefined }
    }
    if (method === 'setup.wake') {
      if (!ready || params.model !== active?.id) {
        throw new WorkbenchRequestError('The selected model changed. Choose your model again.', 409)
      }
      const saved = initiated ? state : await api<WakeState>('/v1/awake', 'POST', {
        action: 'wake', revision: state.revision, operation_id: crypto.randomUUID()
      })
      if (typeof saved.first_wake !== 'number' || saved.first_wake <= 0) {
        throw new WorkbenchRequestError('The Gateway did not confirm first wake. Try again.', 409)
      }
      return { first_wake: saved.first_wake }
    }
    const completed = ready && initiated
    const run = !completed || (method === 'onboarding.set_run' && params.run === true)
    return { run, started: run, eligible: true, step: 'model', needed: !completed, completed, status: completed ? 'done' : 'model' }
  }
  if (method === 'setup.verify_model') {
    const model = models.find(item => item.id === params.model)?.id
    if (!model) throw new WorkbenchRequestError('Refresh the list and choose an available model.', 400)
    // Earlier Gateways ignore unknown fields and probe every configured route.
    if (!catalog.candidate_check) throw new WorkbenchRequestError('Update the Gateway to verify one model at a time.', 409)
    const check = await api<Check>('/v1/models/routing/check', 'POST', { live: true, candidate: model })
    const route = check.routes?.find(item => item.model_id === model)
    const reply = check.reply?.trim()
    if (check.mode !== 'live' || !route?.verified || !reply) {
      if (route?.provider === 'omlx' && route.status === 'probe_failed' && route.reason === 'insufficient_memory') {
        throw new WorkbenchRequestError(
          'oMLX needs more free memory to load this model. Close unused apps or choose a smaller model, then try again.', 409
        )
      }
      throw new WorkbenchRequestError(failures[route?.status ?? ''] ?? 'No verified reply. Check the provider and try again.', 409)
    }
    const saved = await api<{ active: string; routing: { primary: string } }>('/v1/models/select', 'POST', { model })
    if (saved.active !== model || saved.routing?.primary !== model) {
      throw new WorkbenchRequestError('The Gateway did not confirm this default model. Refresh and try again.', 409)
    }
    return { model, reply }
  }
  return {
    ok: ready, ready, provider_configured: ready, model: active?.id ?? '',
    inference_provider: active ? modelProvider(active.id, active) : '', other_providers: models.some(item => item !== active)
  }
}
