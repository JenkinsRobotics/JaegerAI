import { atom } from 'nanostores'

import { gatewayApprovalModes, gatewayApprovalScope, gatewayChoices, type GatewayApprovalMode } from '@/lib/workbench-approvals'
import { usesLocalWorkbench } from '@/lib/workbench-backend'
import { $activeConnectionId } from './connections'

export type ApprovalMode = GatewayApprovalMode
export type ApprovalModeRequester = (method: string, params?: Record<string, unknown>) => Promise<unknown>

const APPROVAL_MODES = new Set<ApprovalMode>(['manual', 'smart', 'off'])
const revisions = new Map<string, number>()
const confirmedModes = new Map<string, ApprovalMode>()

export const $approvalModes = atom<Record<string, ApprovalMode>>({})

// Jaeger's execution mode belongs to the entire local Gateway, across profiles.
// Keep it separate from every saved remote connection's profile preferences.
export const $localApprovals = atom<{
  mode?: ApprovalMode
  disabled: ApprovalMode[]
  saving?: boolean
}>({ disabled: [] })

let localRevision = 0

function localGateway() {
  return usesLocalWorkbench($activeConnectionId.get())
}

async function syncLocalMode(request: ApprovalModeRequester, write?: ApprovalMode): Promise<ApprovalMode> {
  const current = $localApprovals.get()
  if (current.saving) {
    if (!write && current.mode) return current.mode
    throw new Error('Another permission change is in progress.')
  }
  const revision = ++localRevision
  if (write) $localApprovals.set({ ...current, saving: true })
  try {
    const params = { key: 'approvals.mode', scope: 'gateway' }
    const result = (await request(write ? 'config.set' : 'config.get',
      write ? { ...params, value: write, confirmed: true } : params
    )) as { scope?: string; value?: string; disabled?: string[] }
    const mode = gatewayChoices.find(item => item === result?.value)
    if (result?.scope !== 'gateway' || !mode || (write && mode !== write)) {
      throw new Error('The Gateway did not confirm the permission mode.')
    }
    if (localRevision === revision) {
      $localApprovals.set({ mode, disabled: gatewayChoices.filter(item => result.disabled?.includes(item)) })
    }
    return mode
  } catch (error) {
    // On a network error a PUT may already have reached the Gateway.
    if (localRevision === revision) $localApprovals.set({ disabled: [] })
    throw error
  }
}

async function changeLocalMode(request: ApprovalModeRequester, mode: ApprovalMode): Promise<ApprovalMode> {
  const state = $localApprovals.get()
  if (!state.mode || state.disabled.includes(mode) || !gatewayChoices.includes(mode)) {
    throw new Error('That Gateway permission mode is unavailable.')
  }
  if (state.mode === mode) return mode
  const choice = gatewayApprovalModes[mode]
  const { confirmInScope } = await import('./confirm')
  const accepted = await confirmInScope({
    title: `Apply “${choice.label}” to this Gateway?`,
    description: `${choice.description} ${gatewayApprovalScope}`,
    confirmLabel: mode === 'off' ? 'Enable full access' : 'Apply permissions',
    destructive: mode === 'off'
  })
  if (!accepted || !localGateway() || $localApprovals.get().mode !== state.mode) {
    return $localApprovals.get().mode ?? state.mode
  }
  try {
    return await syncLocalMode(request, mode)
  } catch (error) {
    if (localGateway()) await syncLocalMode(request).catch(() => undefined)
    throw error
  }
}

function profileKey(profile: string): string {
  return profile.trim() || 'default'
}

// The gateway's `config.get` / `config.set` are `@_profile_scoped`: a request with no `profile`
// param resolves to the profile the backend was *launched* with. So an unscoped read/write targets
// the launch profile no matter which profile the menu is showing — the UI ends up displaying one
// profile's mode for all of them and a write silently edits the launch profile (#125969). Name the
// profile the call is for; a blank name IS the launch profile, so omit the param (keeping the
// backend's os.environ / session precedence) — the same rule `api/client.ts`'s `profileScoped()` uses.
function scopeToProfile(profile: string, params: Record<string, unknown>): Record<string, unknown> {
  const name = profile.trim()

  return name ? { ...params, profile: name } : params
}

function nextRevision(profile: string): number {
  const revision = (revisions.get(profile) ?? 0) + 1
  revisions.set(profile, revision)

  return revision
}

function normalizeApprovalMode(value: unknown): ApprovalMode {
  const normalized = String(value ?? '')
    .trim()
    .toLowerCase() as ApprovalMode

  return APPROVAL_MODES.has(normalized) ? normalized : 'manual'
}

export function approvalModeForProfile(profile: string): ApprovalMode {
  return $approvalModes.get()[profileKey(profile)] ?? 'smart'
}

function cacheApprovalMode(profile: string, mode: ApprovalMode): void {
  const key = profileKey(profile)
  $approvalModes.set({ ...$approvalModes.get(), [key]: mode })
}

export function reconcileApprovalModeForProfile(profile: string, value: unknown): ApprovalMode {
  const key = profileKey(profile)
  const mode = normalizeApprovalMode(value)
  nextRevision(key)
  confirmedModes.set(key, mode)
  cacheApprovalMode(key, mode)

  return mode
}

export async function syncApprovalModeForProfile(
  requestGateway: ApprovalModeRequester,
  profile: string
): Promise<ApprovalMode> {
  if (localGateway()) return syncLocalMode(requestGateway)
  const key = profileKey(profile)
  const revision = nextRevision(key)

  const result = (await requestGateway('config.get', scopeToProfile(profile, { key: 'approvals.mode' }))) as {
    value?: string
  }

  const mode = normalizeApprovalMode(result?.value)

  if (revisions.get(key) === revision) {
    confirmedModes.set(key, mode)
    cacheApprovalMode(key, mode)
  }

  return mode
}

export async function setApprovalModeForProfile(
  requestGateway: ApprovalModeRequester,
  profile: string,
  mode: ApprovalMode
): Promise<ApprovalMode> {
  if (localGateway()) return changeLocalMode(requestGateway, mode)
  if (mode === 'edits') throw new Error('Allow edits requires the local Jaeger Gateway.')
  const key = profileKey(profile)
  const revision = nextRevision(key)
  cacheApprovalMode(key, mode)

  try {
    const result = (await requestGateway(
      'config.set',
      scopeToProfile(profile, { key: 'approvals.mode', value: mode })
    )) as { value?: string }

    const authoritative = normalizeApprovalMode(result?.value)

    if (revisions.get(key) === revision) {
      confirmedModes.set(key, authoritative)
      cacheApprovalMode(key, authoritative)
    }

    return authoritative
  } catch (error) {
    if (revisions.get(key) === revision) {
      cacheApprovalMode(key, confirmedModes.get(key) ?? 'smart')
    }

    throw error
  }
}
