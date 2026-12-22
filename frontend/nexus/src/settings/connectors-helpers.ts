import type {
  McpAuthState,
  McpOAuthPublicToken,
  McpServer,
  McpServerTool,
  McpToolPermission,
} from '../gateway/types.ts';

export type BadgeTone = 'ok' | 'warn' | 'info' | 'error' | 'muted';

export type AuthBadge = {
  label: string;
  tone: BadgeTone;
};

export function authStateBadge(state: McpAuthState): AuthBadge {
  switch (state) {
    case 'connected':
      return { label: 'Connected', tone: 'ok' };
    case 'needs_auth':
      return { label: 'Needs auth', tone: 'warn' };
    case 'pending':
      return { label: 'Auth pending', tone: 'info' };
    case 'failed':
      return { label: 'Failed', tone: 'error' };
    case 'disabled':
      return { label: 'Disabled', tone: 'muted' };
    default:
      return { label: 'Unknown', tone: 'muted' };
  }
}

export function badgeStyleForTone(tone: BadgeTone): {
  background: string;
  border: string;
  color: string;
} {
  switch (tone) {
    case 'ok':
      return {
        background: 'rgba(84, 210, 146, 0.14)',
        border: '1px solid rgba(84, 210, 146, 0.35)',
        color: '#8ee6b6',
      };
    case 'warn':
      return {
        background: 'rgba(245, 191, 92, 0.16)',
        border: '1px solid rgba(245, 191, 92, 0.4)',
        color: '#ffd688',
      };
    case 'info':
      return {
        background: 'rgba(116, 174, 255, 0.16)',
        border: '1px solid rgba(116, 174, 255, 0.38)',
        color: '#a8ceff',
      };
    case 'error':
      return {
        background: 'rgba(239, 144, 111, 0.16)',
        border: '1px solid rgba(239, 144, 111, 0.4)',
        color: '#f7a98d',
      };
    default:
      return {
        background: 'rgba(160, 160, 184, 0.14)',
        border: '1px solid rgba(160, 160, 184, 0.3)',
        color: 'rgba(242, 242, 242, 0.72)',
      };
  }
}

export function supportsOAuth(server: Pick<McpServer, 'transport' | 'url' | 'oauth'>): boolean {
  if (server.oauth) return true;
  if (server.url && /^https?:\/\//i.test(server.url.trim())) return true;
  const t = server.transport.toLowerCase();
  return t === 'http' || t === 'sse' || t === 'streamable_http' || t === 'streamable-http';
}

export function formatOAuthSummary(oauth?: McpOAuthPublicToken): string {
  if (!oauth) return '';
  const parts: string[] = [];
  if (oauth.expired) {
    parts.push('OAuth token expired');
  } else if (oauth.hasAccessToken) {
    if (oauth.expiresInS !== null && oauth.expiresInS > 0) {
      const mins = Math.max(1, Math.round(oauth.expiresInS / 60));
      parts.push(mins >= 60 ? 'OAuth active · ' + Math.round(mins / 60) + 'h left' : 'OAuth active · ' + mins + 'm left');
    } else {
      parts.push('OAuth active');
    }
  } else {
    parts.push('OAuth configured');
  }
  if (oauth.hasRefreshToken) parts.push('refresh available');
  if (oauth.scope) parts.push('scope: ' + oauth.scope);
  return parts.join(' · ');
}

export function permissionLabel(mode: McpToolPermission): string {
  switch (mode) {
    case 'allow':
      return 'Allow';
    case 'block':
      return 'Block';
    default:
      return 'Ask';
  }
}

export function summarizeToolPermissions(tools: readonly McpServerTool[]): {
  allow: number;
  ask: number;
  block: number;
  total: number;
} {
  let allow = 0;
  let ask = 0;
  let block = 0;
  for (const t of tools) {
    if (t.permission === 'allow') allow += 1;
    else if (t.permission === 'block') block += 1;
    else ask += 1;
  }
  return { allow, ask, block, total: tools.length };
}

export function diffToolPermissions(
  tools: readonly McpServerTool[],
  draft: Readonly<Record<string, McpToolPermission>>,
): Record<string, McpToolPermission> {
  const diff: Record<string, McpToolPermission> = {};
  for (const t of tools) {
    const next = draft[t.name];
    if (next && next !== t.permission) {
      diff[t.name] = next;
    }
  }
  return diff;
}
