import { useStore } from '@nanostores/react'
import { useSyncExternalStore } from 'react'

import { useI18n } from '@/i18n'
import { gatewayApprovalModes, gatewayApprovalScope, gatewayChoices } from '@/lib/workbench-approvals'
import { usesLocalWorkbench } from '@/lib/workbench-backend'
import { offlineStatus, watchOfflineOnly } from '@/lib/workbench-preferences'
import { $approvalModes, $localApprovals, type ApprovalMode } from '@/store/approval-mode'
import { $activeConnectionId } from '@/store/connections'

const profileChoices: ApprovalMode[] = ['manual', 'smart', 'off']

export function useApprovalControls(profile: string) {
  const { t } = useI18n()
  const copy = t.shell.approvalMode
  const local = usesLocalWorkbench(useStore($activeConnectionId))
  const offline = useSyncExternalStore(watchOfflineOnly, () => local && offlineStatus(), () => false)
  const gateway = useStore($localApprovals)
  const profiles = useStore($approvalModes)
  const current = local ? gateway.mode : profiles[profile.trim() || 'default'] ?? 'smart'
  const labelFor = (value: ApprovalMode) =>
    local || value === 'edits' ? gatewayApprovalModes[value].label : copy[value]
  const descriptionFor = (value: ApprovalMode) =>
    local || value === 'edits' ? gatewayApprovalModes[value].description : copy[`${value}Description`]
  const scope = offline
    ? 'New local chat turns stay offline regardless of the Gateway setting below. Change Offline only in Settings → System.'
    : gatewayApprovalScope
  return {
    choices: local ? gatewayChoices : profileChoices,
    current,
    descriptionFor,
    disabled: (value: ApprovalMode) =>
      local && (!current || Boolean(gateway.saving) || gateway.disabled.includes(value)),
    label: offline === null ? 'Chat blocked' : offline ? 'Offline only' : current ? labelFor(current) : 'Permissions unavailable',
    labelFor,
    local,
    offline,
    scope: local ? scope : undefined,
    title: local ? 'Gateway permissions' : copy.title
  }
}
