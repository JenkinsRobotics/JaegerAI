import { type Fields, type GatewayApi, WorkbenchRequestError } from './workbench-backend'

export const gatewayApprovalModes = {
  manual: {
    id: 'ask_on_write', label: 'Ask first',
    description: 'Ask before edits and commands unless an existing rule allows them.'
  },
  edits: {
    id: 'auto_accept_edits', label: 'Auto-approve edits',
    description: 'Allow workspace file edits. Ask before commands without a grant.'
  },
  smart: {
    id: 'workspace_sandbox', label: 'Auto-approve workspace',
    description: 'Allow routine edits and commands in the workspace sandbox. Ask when needed.'
  },
  off: {
    id: 'full_access', label: 'Full access',
    description: 'Allow local commands and edits outside the workspace with host and network access.'
  }
} as const

export type GatewayApprovalMode = keyof typeof gatewayApprovalModes
export const gatewayChoices = Object.keys(gatewayApprovalModes) as GatewayApprovalMode[]
export const gatewayApprovalScope = 'Applies to this Gateway across chats. Specialist restrictions still apply. Sending, publishing and spending require owner approval.'

type ExecutionMode = {
  autonomy_mode: string
  modes?: Array<{ id: string; disabled?: boolean }>
  ok: boolean
}

export async function approvalConfig(api: GatewayApi, params: Fields, write = false) {
  let result: ExecutionMode
  if (write) {
    const requested = gatewayChoices.find(mode => mode === params.value)
    if (!requested || params.scope !== 'gateway' || params.confirmed !== true || params.profile) {
      throw new WorkbenchRequestError('Confirm the permission change for this Gateway.', 400)
    }
    result = await api<ExecutionMode>('/v1/execution-mode', 'PUT', {
      autonomy_mode: gatewayApprovalModes[requested].id
    })
  } else {
    result = await api<ExecutionMode>('/v1/execution-mode')
  }
  const value = gatewayChoices.find(mode => gatewayApprovalModes[mode].id === result?.autonomy_mode)
  if (!value || result.ok !== true || (write && value !== params.value)) {
    throw new WorkbenchRequestError('The Gateway did not confirm its permission mode.', 409)
  }
  const disabled = gatewayChoices.filter(mode =>
    result.modes?.some(item => item.id === gatewayApprovalModes[mode].id && item.disabled === true)
  )
  return { key: 'approvals.mode', value, disabled, scope: 'gateway' }
}
