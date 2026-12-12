import { useStore } from '@nanostores/react'
import { computed } from 'nanostores'
import { useEffect } from 'react'

import type { StatusbarItem } from '@/app/shell/statusbar-controls'
import { findGroup, findGroupOfPane } from '@/components/pane-shell/tree/model'
import {
  $activeTreeGroup,
  $collapsedTreeSides,
  $dismissedPanes,
  $hiddenTreePanes,
  $layoutTree,
  isPaneVisible
} from '@/components/pane-shell/tree/store'
import {
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator
} from '@/components/ui/dropdown-menu'
import { $registryVersion, registry } from '@/contrib/registry'
import type { PluginWorkspaceOptions } from '@/contrib/types'
import { useApprovalControls } from '@/app/shell/use-approval-controls'
import { useI18n } from '@/i18n'
import { notifyError } from '@/store/notifications'
import { Shield, ShieldOff } from '@/lib/icons'
import {
  type ApprovalMode,
  type ApprovalModeRequester,
  setApprovalModeForProfile,
  syncApprovalModeForProfile
} from '@/store/approval-mode'
import { $lastApprovalContentPane, isApprovalContentPane } from '@/store/session-focus'

const declaresPerProfileApprovals = (paneId: string): boolean =>
  (registry.getArea('panes').find(c => c.id === paneId)?.data as Partial<PluginWorkspaceOptions> | undefined)
    ?.approvalScope === 'per-profile'

// A workspace that declares `approvalScope: 'per-profile'` (a group room) runs several
// independently gated profiles, so the ambient profile's mode neither describes nor controls it.
const $showsPerProfileWorkspace = computed(
  [
    $activeTreeGroup,
    $layoutTree,
    $lastApprovalContentPane,
    $dismissedPanes,
    $hiddenTreePanes,
    $collapsedTreeSides,
    $registryVersion
  ],
  (groupId, tree, remembered) => {
    const active = tree && groupId ? findGroup(tree, groupId)?.active : undefined
    const visible = (paneId?: null | string) => (paneId && isPaneVisible(paneId) ? paneId : undefined)

    // A preview fronting the remembered pane's group covers it without leaving it.
    const covered = (paneId: null | string) => {
      if (!paneId || !tree || $hiddenTreePanes.get().has(paneId) || $dismissedPanes.get().has(paneId)) {
        return undefined
      }

      const front = findGroupOfPane(tree, paneId)?.active

      return front && !isApprovalContentPane(front) && visible(front) ? paneId : undefined
    }

    const content =
      (isApprovalContentPane(active) && visible(active)) ||
      visible(remembered) ||
      covered(remembered) ||
      visible(tree ? findGroupOfPane(tree, 'workspace')?.active : undefined)

    return Boolean(content && declaresPerProfileApprovals(content))
  }
)

export function useApprovalModeStatusbarItem(
  profile: string,
  requestGateway: ApprovalModeRequester,
  gatewayState: string,
  // Identity of the route the profile is served on (the active socket): a
  // move between gateways that serve the same profile name re-reads the mode.
  routeIdentity?: unknown
): StatusbarItem {
  const { t } = useI18n()
  const copy = t.shell.approvalMode
  const controls = useApprovalControls(profile)
  const mode = controls.current
  const hasProfileTarget = !useStore($showsPerProfileWorkspace)

  useEffect(() => {
    // The shell (and this chip) mount before the gateway socket opens at
    // boot, and a sync issued that early rejects with "Hermes gateway
    // unavailable" — the swallow below then leaves the chip on its
    // optimistic 'smart' default until some later session event reconciles
    // it. Gate on the open socket and re-run when it opens (or a reconnect
    // lands), the same way useStatusSnapshot does.
    if (gatewayState !== 'open') {
      return
    }

    void syncApprovalModeForProfile(requestGateway, profile).catch(() => undefined)
  }, [gatewayState, profile, requestGateway, routeIdentity])

  if (!hasProfileTarget && !controls.local) {
    return {
      icon: <Shield className="size-3.5 opacity-70" />,
      id: 'approval-mode',
      label: copy.perProfile,
      menuAlign: 'end',
      menuClassName: 'w-72 p-1',
      menuContent: <DropdownMenuLabel className="whitespace-normal">{copy.perProfileDescription}</DropdownMenuLabel>,
      title: copy.perProfileDescription,
      variant: 'menu'
    }
  }

  return {
    className: mode === 'off' ? 'bg-(--chrome-action-hover) text-foreground' : undefined,
    icon: mode === 'off' && !controls.offline ? <ShieldOff className="size-3.5" /> : <Shield className="size-3.5 opacity-70" />,
    id: 'approval-mode',
    label: controls.label,
    menuAlign: 'end',
    menuClassName: 'w-72 p-1',
    menuContent: (
      <>
        <DropdownMenuLabel>{controls.title}</DropdownMenuLabel>
        {controls.scope && <p className="px-2 pb-1 text-xs text-(--ui-text-tertiary)">{controls.scope}</p>}
        <DropdownMenuSeparator />
        <DropdownMenuRadioGroup
          onValueChange={value => {
            void setApprovalModeForProfile(requestGateway, profile, value as ApprovalMode).catch(error => notifyError(error, 'Could not update permissions.'))
          }}
          value={mode}
        >
          {controls.choices.map(value => (
            <DropdownMenuRadioItem className="items-start gap-2" disabled={controls.disabled(value)} key={value} value={value}>
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="text-xs text-foreground">{controls.labelFor(value)}</span>
                <span className="text-[0.6875rem] leading-snug text-(--ui-text-tertiary)">{controls.descriptionFor(value)}</span>
              </span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </>
    ),
    title: controls.local ? `${controls.title} · ${controls.label}` : copy.ariaLabel(controls.label),
    variant: 'menu'
  }
}
