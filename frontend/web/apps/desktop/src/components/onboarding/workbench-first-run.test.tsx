import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { useFirstRunOnboarding } from '@/app/contrib/hooks/use-first-run-onboarding'
import type { GatewayApi } from '@/lib/workbench-backend'
import { WorkbenchChat } from '@/lib/workbench-chat'
import { WorkbenchHttp } from '@/lib/workbench-http'
import { setPrimaryGatewayConnection } from '@/store/gateway'
import type { OnboardingRequest } from '@/store/onboarding-run'

import { DesktopOnboardingOverlay } from '.'

afterEach(() => {
  cleanup()
  setPrimaryGatewayConnection(null)
  vi.unstubAllGlobals()
})

it('opens the model guide on the local browser host and clears it after a verified reply', async () => {
  vi.stubGlobal('__JAEGER_WORKBENCH__', true)
  vi.stubGlobal('__JAEGER_UI_SURFACE__', 'webapp')
  setPrimaryGatewayConnection({ mode: 'local', connectionId: 'local' })
  let active = ''
  const model = 'qwen:9b'
  const api = vi.fn(async (path: string) => {
    switch (path) {
      case '/v1/models':
      case '/v1/models?refresh=1':
        return { active, models: [{ id: model, chat_capable: true, is_cloud: false }], candidate_check: true }
      case '/v1/models/routing/check':
        return { mode: 'live', reply: 'OK', routes: [{ model_id: model, verified: true }] }
      case '/v1/models/select':
        active = model
        return { active, routing: { primary: active } }
      default:
        throw new Error(path)
    }
  }) as GatewayApi
  const http = new WorkbenchHttp(api, new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn()))
  const request: OnboardingRequest = (method, params) => http.rpc(method, params ?? {}) as never
  const onCompleted = vi.fn()
  const open = vi.fn()
  function Host() {
    useFirstRunOnboarding(request, open, true)
    return <DesktopOnboardingOverlay enabled profile="default" requestGateway={request} onCompleted={onCompleted} />
  }

  render(<Host />)
  fireEvent.change(await screen.findByRole('combobox'), { target: { value: model } })
  expect(active).toBe('')
  fireEvent.click(screen.getByRole('button', { name: 'Verify and use model' }))
  expect(await screen.findByText('OK')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(active).toBe(model)
  expect(onCompleted).toHaveBeenCalled()
  expect(open).not.toHaveBeenCalled()
})
