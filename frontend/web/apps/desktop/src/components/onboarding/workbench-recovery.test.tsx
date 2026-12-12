import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { GatewayApi } from '@/lib/workbench-backend'
import { workbenchSetup } from '@/lib/workbench-setup'
import { setPrimaryGatewayConnection } from '@/store/gateway'
import { $gatewayReadyAt } from '@/store/live-sync'
import { $setupGuidePhase } from '@/store/onboarding-phase'
import { ONBOARDING_DECIDE_OFFER_MS } from '@/store/onboarding-presence'
import { $decideExit, $guideRecovery, decideOnboarding, finishOnboarding, type OnboardingRequest } from '@/store/setup-guide'

import { DesktopOnboardingOverlay } from '.'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  $gatewayReadyAt.set(null)
  $guideRecovery.set(null)
  $setupGuidePhase.set('idle')
  setPrimaryGatewayConnection(null)
  vi.unstubAllGlobals()
})

function localRequest(api: GatewayApi): OnboardingRequest {
  vi.stubGlobal('__JAEGER_WORKBENCH__', true)
  vi.stubGlobal('__JAEGER_UI_SURFACE__', 'webapp')
  setPrimaryGatewayConnection({ mode: 'local', connectionId: 'local' })
  return (method, params) => workbenchSetup(api, method, params ?? {}) as never
}

it.each(['/v1/models', '/v1/awake'])('blocks chat on a failed %s read and retries without inference', async failed => {
  let offline = true
  const reads: string[] = []
  const request = localRequest((async (path: string, method?: string) => {
    reads.push((method ?? 'GET') + ' ' + path)
    if (offline && path === failed) throw new Error('Unavailable')
    if (path === '/v1/awake') return { first_wake: null, revision: 0 }
    return { active: '', models: [] }
  }) as GatewayApi)
  await decideOnboarding(request, true)
  render(<DesktopOnboardingOverlay enabled profile="default" requestGateway={request} />)
  const dialog = await screen.findByRole('dialog', { name: 'Could not check setup' })
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.getByRole('dialog')).toBe(dialog)
  expect(screen.getAllByRole('button')).toHaveLength(1)
  offline = false
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(/No chat models found/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Later' })).toBeNull()
  expect(reads.every(read => /^GET \/v1\/(awake|models)(\?refresh=1)?$/.test(read))).toBe(true)
})

it('replaces a stalled local decision with Retry and ignores its late success', async () => {
  vi.useFakeTimers()
  const pending = Promise.withResolvers<unknown>()
  let stalled = true
  const request = localRequest((async (path: string) => {
    if (path === '/v1/awake') return stalled ? pending.promise : { first_wake: null, revision: 0 }
    return { active: 'local', models: [{ id: 'local' }], default_configured: true }
  }) as GatewayApi)
  $gatewayReadyAt.set(Date.now())
  const decision = decideOnboarding(request, true)
  await vi.advanceTimersByTimeAsync(ONBOARDING_DECIDE_OFFER_MS + 1)
  expect($decideExit.get()).toBeNull()
  expect($guideRecovery.get()).toBeTruthy()
  await decision
  stalled = false
  await $guideRecovery.get()!.retry()
  expect($setupGuidePhase.get()).toBe('shown')
  await act(async () => { pending.resolve({ first_wake: 123, revision: 1 }) })
  expect($setupGuidePhase.get()).toBe('shown')
})

it('keeps the local guide open when completion does not confirm a saved first Wake', async () => {
  const request = localRequest((async (path: string) => {
    if (path === '/v1/awake') return { first_wake: null, revision: 0 }
    return { active: 'local', models: [{ id: 'local' }], default_configured: true }
  }) as GatewayApi)
  await decideOnboarding(request, true)
  await expect(finishOnboarding('done')).rejects.toThrow('could not confirm setup')
  expect($setupGuidePhase.get()).toBe('shown')
})

it('keeps the existing slow-start exit for the generic guide', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('__JAEGER_WORKBENCH__', false)
  const pending = Promise.withResolvers<unknown>()
  $gatewayReadyAt.set(Date.now())
  const decision = decideOnboarding(() => pending.promise as never, true)
  await vi.advanceTimersByTimeAsync(ONBOARDING_DECIDE_OFFER_MS + 1)
  expect($decideExit.get()).toBeTypeOf('function')
  $decideExit.get()!()
  pending.resolve({ run: true, eligible: true, started: true })
  await decision
  expect($setupGuidePhase.get()).toBe('idle')
  expect($guideRecovery.get()).toBeNull()
})
