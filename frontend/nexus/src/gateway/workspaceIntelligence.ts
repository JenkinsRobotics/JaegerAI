// Gateway client module for Phase 8D Workspace Intelligence.
// Keeps all `/v1/sessions/{id}/workspace-*` HTTP traffic cleanly inside `src/gateway/`.

export type WorkspacePaneKind =
  | 'editor'
  | 'terminal'
  | 'files'
  | 'review'
  | 'research'
  | 'dashboard'
  | 'documents'
  | 'worldview';

export type WorkspaceDiagnostic = {
  severity: 'error' | 'warning' | 'info' | 'hint';
  line: number | null;
  message: string;
  source?: string;
};

export type WorkspaceEditorContext = {
  active_file: string;
  language?: string;
  cursor_line?: number | null;
  cursor_column?: number | null;
  selection_excerpt?: string;
  dirty?: boolean;
  diagnostics?: WorkspaceDiagnostic[];
};

export type WorkspaceTerminalContext = {
  tab_id?: string;
  title?: string;
  cwd?: string;
  last_exit_code?: number | null;
  output_tail?: string;
};

export type WorkspaceFilesContext = {
  selected_paths: string[];
  active_branch?: string;
};

export type WorkspaceReviewContext = {
  active_file: string;
  hunk_count?: number;
  rejected_hunks?: number;
};

export type WorkspaceGenericPaneContext = {
  title?: string;
  target_id?: string;
  summary?: string;
};

export type WorkspaceContextPatch = {
  active_pane?: WorkspacePaneKind | null;
  open_panes?: WorkspacePaneKind[];
  client_available?: boolean;
  editor?: WorkspaceEditorContext;
  terminal?: WorkspaceTerminalContext;
  files?: WorkspaceFilesContext;
  review?: WorkspaceReviewContext;
  research?: WorkspaceGenericPaneContext;
  dashboard?: WorkspaceGenericPaneContext;
  documents?: WorkspaceGenericPaneContext;
  worldview?: WorkspaceGenericPaneContext;
};

export type WorkspaceContextSnapshot = {
  ok?: boolean;
  session_id: string;
  active_pane: WorkspacePaneKind | null;
  open_panes: WorkspacePaneKind[];
  client_available: boolean;
  panes: {
    editor?: WorkspaceEditorContext;
    terminal?: WorkspaceTerminalContext;
    files?: WorkspaceFilesContext;
    review?: WorkspaceReviewContext;
    research?: WorkspaceGenericPaneContext;
    dashboard?: WorkspaceGenericPaneContext;
    documents?: WorkspaceGenericPaneContext;
    worldview?: WorkspaceGenericPaneContext;
  };
  last_command: WorkspaceCommandEvent | null;
  updated_at: number;
};

export type WorkspaceCommandKind =
  | 'workspace.focusPane'
  | 'workspace.openFile'
  | 'workspace.revealLine'
  | 'workspace.selectDiffFile'
  | 'workspace.focusTerminal';

export type WorkspaceCommandEvent = {
  command_id: string;
  kind: WorkspaceCommandKind;
  session_id: string;
  pane: WorkspacePaneKind | null;
  file_path: string | null;
  line: number | null;
  payload: Record<string, unknown>;
  issued_at: number;
};

export type WorkspaceCommandReceipt = {
  command_id: string;
  kind: WorkspaceCommandKind;
  session_id: string;
  accepted: boolean;
  delivered: boolean;
  client_available: boolean;
  pane: WorkspacePaneKind | null;
  file_path: string | null;
  line: number | null;
  detail: string;
};

export type WorkspaceWsEvent =
  | { type: 'contextUpdated'; state: WorkspaceContextSnapshot }
  | { type: 'command'; event: WorkspaceCommandEvent };

export function translateWorkspaceWsEvent(eventName: string, payload: unknown): WorkspaceWsEvent | null {
  if (!payload || typeof payload !== 'object') return null;
  if (eventName === 'workspace.contextUpdated') {
    return { type: 'contextUpdated', state: payload as WorkspaceContextSnapshot };
  }
  if (eventName === 'workspace.command') {
    return { type: 'command', event: payload as WorkspaceCommandEvent };
  }
  return null;
}

export interface WorkspaceIntelligenceAPI {
  getContext(sessionId: string): Promise<WorkspaceContextSnapshot>;
  updateContext(sessionId: string, patch: WorkspaceContextPatch): Promise<WorkspaceContextSnapshot>;
  dispatchCommand(
    sessionId: string,
    command: WorkspaceCommandKind,
    payload: Record<string, unknown>,
  ): Promise<{ ok: boolean; receipt: WorkspaceCommandReceipt; event: WorkspaceCommandEvent }>;
}

export function createWorkspaceIntelligenceClient(baseUrl: string, authToken?: string): WorkspaceIntelligenceAPI {
  const origin = baseUrl.replace(/\/+$/, '');
  const headers = (withJson: boolean): Record<string, string> => {
    const out: Record<string, string> = { 'Sec-Fetch-Site': 'same-origin' };
    if (withJson) out['Content-Type'] = 'application/json';
    if (authToken) out.Authorization = `Bearer ${authToken}`;
    return out;
  };

  async function request<T>(path: string, init: RequestInit): Promise<T> {
    const res = await fetch(`${origin}${path}`, { ...init, cache: 'no-store' });
    const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      const msg =
        typeof data.error === 'string' && data.error
          ? data.error
          : `Workspace intelligence request failed (${res.status})`;
      throw new Error(msg);
    }
    return data as T;
  }

  return {
    getContext(sessionId: string) {
      return request<WorkspaceContextSnapshot>(`/v1/sessions/${encodeURIComponent(sessionId)}/workspace-context`, {
        method: 'GET',
        headers: headers(false),
      });
    },
    updateContext(sessionId: string, patch: WorkspaceContextPatch) {
      return request<WorkspaceContextSnapshot>(`/v1/sessions/${encodeURIComponent(sessionId)}/workspace-context`, {
        method: 'PUT',
        headers: headers(true),
        body: JSON.stringify(patch),
      });
    },
    dispatchCommand(sessionId: string, command: WorkspaceCommandKind, payload: Record<string, unknown>) {
      return request<{ ok: boolean; receipt: WorkspaceCommandReceipt; event: WorkspaceCommandEvent }>(
        `/v1/sessions/${encodeURIComponent(sessionId)}/workspace-command`,
        {
          method: 'POST',
          headers: headers(true),
          body: JSON.stringify({ command, payload }),
        },
      );
    },
  };
}
