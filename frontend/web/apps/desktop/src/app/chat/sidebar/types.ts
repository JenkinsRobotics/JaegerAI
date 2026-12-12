import type { ComponentProps } from 'react'

import type { Sidebar } from '@/components/ui/sidebar'
import type { SessionInfo } from '@/hermes'
import type { AgentProfileRoute } from '@/store/profile'

import type { NewSessionSplitHandler } from '../new-session-drag'
import type { AppView } from '../../routes'
import type { SidebarNavItem } from '../../types'

export interface ChatSidebarProps extends ComponentProps<typeof Sidebar> {
  currentView: AppView
  onNavigate: (item: SidebarNavItem) => void
  onLoadMoreSessions: () => Promise<void> | void
  onRetrySessions: () => Promise<void> | void
  onLoadMoreMessaging?: (platform: string) => Promise<void> | void
  onResumeSession: (sessionId: string, session?: SessionInfo) => void
  onDeleteSession: (sessionId: string, session?: SessionInfo) => void
  onArchiveSession: (sessionId: string, session?: SessionInfo) => void
  onBranchSession: (sessionId: string, profile?: string, session?: SessionInfo) => void
  onNewSessionInWorkspace: (path: null | string, owner?: AgentProfileRoute) => void
  /** Create a brand-new session and open it as a tile. `dir` is the dock edge
   *  (or `center` to stack a tab); `anchor`/`before` optionally pin it to a
   *  specific zone / tab-strip slot, and `cwd` pins it to a project's path —
   *  used by the new-session drags (the "New session" row and the project "+"
   *  buttons), which land a fresh session exactly where it's dropped. The
   *  context-menu "Open in split" path passes just a `dir`. */
  onNewSessionSplit: NewSessionSplitHandler
  onManageCronJob: (jobId: string) => void
  onTriggerCronJob: (jobId: string) => Promise<void>
}
