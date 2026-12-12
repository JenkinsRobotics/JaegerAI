import { useStore } from '@nanostores/react'
import { useState } from 'react'

import { useSessionView } from '@/app/chat/session-view'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger
} from '@/components/ui/dropdown-menu'
import { releaseTypingFocus } from '@/components/ui/keyboard-first'
import { HOVERABLE_TIP_DELAY_MS, Tip } from '@/components/ui/tooltip'
import { useApprovalControls } from '@/app/shell/use-approval-controls'
import { useI18n } from '@/i18n'
import { notifyError } from '@/store/notifications'
import { selectDesktopPaths } from '@/lib/desktop-fs'
import { displayPath, pathLeaf } from '@/lib/display-path'
import { Check, ChevronDown, FolderOpen, Pencil, Plus, Shield, ShieldOff } from '@/lib/icons'
import { isSamePath } from '@/lib/path-compare'
import { cn } from '@/lib/utils'
import { requestGatewayForActiveRoute } from '@/store/active-route-request'
import { type ApprovalMode, setApprovalModeForProfile } from '@/store/approval-mode'
import { copyFilePath } from '@/store/file-actions'
import { revealFileInTree } from '@/store/layout'
import { $activeGatewayProfile } from '@/store/profile'
import {
  $projectTree,
  openProjectAddFolder,
  openProjectCreate,
  openProjectRename,
  projectIdForCwd,
  projectNameForCwd,
  projectRootCwd,
  refreshProjectTree,
  requestStartHomeSession,
  scanAndRecordRepos,
  setActiveProject
} from '@/store/projects'
import { $currentCwd, $gatewayState } from '@/store/session'

const PILL = cn(
  'h-(--composer-control-size) min-w-0 shrink gap-1 rounded-md px-2 text-xs font-normal',
  'text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground'
)

export interface ComposerWorkspaceControlsProps {
  busy: boolean
  cwd?: null | string
  disabled: boolean
  onChangeCwd?: (cwd: string, sessionId?: string) => Promise<void>
  profile?: null | string
  sessionId?: null | string
}

/** Project / working directory picker + Approval mode selector in the redesigned composer top row. */
export function ComposerWorkspaceControls({
  busy,
  cwd: cwdProp,
  disabled,
  onChangeCwd,
  profile,
  sessionId
}: ComposerWorkspaceControlsProps) {
  return (
    <div className="flex min-w-0 items-center gap-1" data-slot="composer-workspace-controls">
      <ComposerProjectPill
        busy={busy}
        cwd={cwdProp}
        disabled={disabled}
        onChangeCwd={onChangeCwd}
        sessionId={sessionId}
      />
      <ComposerApprovalPill disabled={disabled} profile={profile} />
    </div>
  )
}

export function ComposerProjectPill({
  busy,
  cwd: cwdProp,
  disabled,
  onChangeCwd,
  sessionId
}: {
  busy: boolean
  cwd?: null | string
  disabled: boolean
  onChangeCwd?: (cwd: string, sessionId?: string) => Promise<void>
  sessionId?: null | string
}) {
  const { t } = useI18n()
  const view = useSessionView()
  const viewCwd = useStore(view.$cwd)
  const globalCwd = useStore($currentCwd)
  const projects = useStore($projectTree)
  const [open, setOpen] = useState(false)

  const effectiveCwd = (cwdProp || viewCwd || globalCwd || '').trim()

  const isHome = !effectiveCwd
  const projectName = isHome ? '' : projectNameForCwd(effectiveCwd)
  const activeProjectId = projectIdForCwd(effectiveCwd)
  const activeProject = activeProjectId ? projects.find(project => project.id === activeProjectId) : undefined
  const label = isHome ? t.sidebar.projects.home : projectName || pathLeaf(effectiveCwd)
  const fullPath = isHome ? t.sidebar.projects.home : displayPath(effectiveCwd)

  const pickableProjects = projects
    .filter(project => !project.isNoProject)
    .map(project => ({ cwd: projectRootCwd(project), project }))
    .filter(entry => Boolean(entry.cwd))

  const setMenuOpen = (next: boolean) => {
    setOpen(next)

    if (next && projects.length === 0) {
      void refreshProjectTree().finally(() => void scanAndRecordRepos())
    }

    if (!next) {
      releaseTypingFocus()
    }
  }

  const pickDirectory = async () => {
    if (!onChangeCwd) {
      return
    }

    const [dir] = await selectDesktopPaths({
      defaultPath: effectiveCwd || undefined,
      directories: true,
      multiple: false,
      title: t.rightSidebar.changeCwdTitle
    })

    if (dir) {
      await onChangeCwd(dir, sessionId ?? undefined)
    }
  }

  return (
    <DropdownMenu onOpenChange={setMenuOpen} open={open}>
      <Tip delayDuration={HOVERABLE_TIP_DELAY_MS} hoverable label={fullPath} side="top">
        <DropdownMenuTrigger asChild>
          <Button
            aria-label={`${t.shell.statusbar.toggleWorkspace}: ${label}`}
            className={PILL}
            data-testid="composer-project-pill"
            disabled={disabled}
            type="button"
            variant="ghost"
          >
            {isHome ? (
              <Codicon className="shrink-0 opacity-70" name="home" size="0.75rem" />
            ) : (
              <FolderOpen className="size-3 shrink-0 opacity-70" />
            )}
            <span className="truncate">{label}</span>
            <ChevronDown className="size-2.5 shrink-0 opacity-50" />
          </Button>
        </DropdownMenuTrigger>
      </Tip>
      <DropdownMenuContent align="start" className="w-64 p-1" side="top" sideOffset={8}>
        <DropdownMenuLabel className="truncate font-mono text-[0.6875rem] font-normal text-(--ui-text-tertiary)">
          {fullPath}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          disabled={busy}
          onSelect={() => {
            if (!isHome) {
              requestStartHomeSession({ openTab: true })
            }
          }}
        >
          <Codicon className="shrink-0 opacity-70" name="home" size="0.875rem" />
          <span className="min-w-0 flex-1 truncate">{t.sidebar.projects.home}</span>
          {isHome && <Check className="size-3.5 shrink-0 opacity-80" />}
        </DropdownMenuItem>
        {onChangeCwd && pickableProjects.length > 0 && (
          <>
            {pickableProjects.slice(0, 8).map(({ cwd: projectCwd, project }) => {
              const isCurrent = !isHome && project.id === activeProjectId
              // A worktree or subfolder chat belongs to the project without
              // sitting at its root, so picking the project still moves it.
              const atProjectRoot = !isHome && isSamePath(projectCwd, effectiveCwd)

              return (
                <DropdownMenuItem
                  disabled={busy}
                  key={project.id}
                  onSelect={() => {
                    if (atProjectRoot) {
                      return
                    }

                    if (!project.isAuto) {
                      void setActiveProject(project.id).catch(() => undefined)
                    }

                    void onChangeCwd(projectCwd, sessionId ?? undefined)
                  }}
                >
                  <FolderOpen className="size-3.5 shrink-0 opacity-70" />
                  <span className="min-w-0 flex-1 truncate">{project.label}</span>
                  {isCurrent && <Check className="size-3.5 shrink-0 opacity-80" />}
                </DropdownMenuItem>
              )
            })}
            <DropdownMenuSeparator />
          </>
        )}
        {onChangeCwd && (
          <DropdownMenuItem disabled={busy} onSelect={() => void pickDirectory()}>
            <FolderOpen className="size-3.5 shrink-0 opacity-70" />
            <span>{t.rightSidebar.changeCwdTitle}</span>
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onSelect={() => openProjectCreate()}>
          <Plus className="size-3.5 shrink-0 opacity-70" />
          <span>{t.sidebar.projects.newButton}</span>
        </DropdownMenuItem>
        {activeProject && !activeProject.isAuto && (
          <>
            <DropdownMenuItem
              onSelect={() => openProjectRename({ id: activeProject.id, name: activeProject.label })}
            >
              <Pencil className="size-3.5 shrink-0 opacity-70" />
              <span>{t.sidebar.projects.menuRename}</span>
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => openProjectAddFolder({ id: activeProject.id, name: activeProject.label })}
            >
              <FolderOpen className="size-3.5 shrink-0 opacity-70" />
              <span>{t.sidebar.projects.menuAddFolder}</span>
            </DropdownMenuItem>
          </>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={isHome} onSelect={() => void copyFilePath(effectiveCwd)}>
          <span>{t.fileMenu.copyPath}</span>
        </DropdownMenuItem>
        <DropdownMenuItem disabled={isHome} onSelect={() => revealFileInTree(effectiveCwd)}>
          <span>{t.fileMenu.revealInSidebar}</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function ComposerApprovalPill({
  disabled,
  profile
}: {
  disabled: boolean
  profile?: null | string
}) {
  const activeProfile = useStore($activeGatewayProfile)
  const gatewayState = useStore($gatewayState)
  const [open, setOpen] = useState(false)

  const targetProfile = (profile || activeProfile || 'default').trim() || 'default'
  const controls = useApprovalControls(targetProfile)
  const mode = controls.current

  const setMenuOpen = (next: boolean) => {
    setOpen(next)

    if (!next) {
      releaseTypingFocus()
    }
  }

  const label = controls.label
  const title = `${controls.title}: ${label}`

  return (
    <DropdownMenu onOpenChange={setMenuOpen} open={open}>
      <Tip delayDuration={HOVERABLE_TIP_DELAY_MS} hoverable label={title} side="top">
        <DropdownMenuTrigger asChild>
          <Button
            aria-label={title}
            className={cn(PILL, 'shrink-0', mode === 'off' && 'text-foreground')}
            data-testid="composer-approval-pill"
            disabled={disabled || gatewayState !== 'open'}
            type="button"
            variant="ghost"
          >
            {mode === 'off' ? (
              <ShieldOff className="size-3 shrink-0" />
            ) : (
              <Shield className="size-3 shrink-0 opacity-70" />
            )}
            <span>{label}</span>
            <ChevronDown className="size-2.5 shrink-0 opacity-50" />
          </Button>
        </DropdownMenuTrigger>
      </Tip>
      <DropdownMenuContent align="start" className="w-72 p-1" side="top" sideOffset={8}>
        <DropdownMenuLabel>{controls.title}</DropdownMenuLabel>
        {controls.scope && <p className="px-2 pb-1 text-xs text-(--ui-text-tertiary)">{controls.scope}</p>}
        <DropdownMenuSeparator />
        <DropdownMenuRadioGroup
          onValueChange={value => {
            void setApprovalModeForProfile(
              (method, params) => requestGatewayForActiveRoute(targetProfile, method, params),
              targetProfile,
              value as ApprovalMode
            ).catch(error => notifyError(error, 'Could not update permissions.'))
          }}
          value={mode}
        >
          {controls.choices.map(value => (
            <DropdownMenuRadioItem className="items-start gap-2" disabled={controls.disabled(value)} key={value} value={value}>
              <div className="min-w-0">
                <div className="font-medium text-foreground">{controls.labelFor(value)}</div>
                <div className="text-[0.6875rem] leading-snug text-(--ui-text-tertiary)">{controls.descriptionFor(value)}</div>
              </div>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
