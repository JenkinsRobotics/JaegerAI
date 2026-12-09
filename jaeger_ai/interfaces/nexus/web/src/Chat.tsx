// Thin compatibility mount delegating Nexus Chat to the shared @jaeger/ui-features view.
import { NativeFeatureRoute } from '@jaeger/ui-features';
import { ErrorBoundary } from '@jaeger/ui-kit';

export type ChatCompatProps = {
  session?: string;
  compact?: boolean;
  baseUrl?: string;
  onNavigate?: (page: string, draft?: string) => void;
};

export function Chat({
  session = 'sess_jaeger_chat',
  baseUrl = '',
  onNavigate,
}: ChatCompatProps) {
  return (
    <ErrorBoundary label="Chat">
      <NativeFeatureRoute
        page="ai-chat"
        session={session}
        workspaceBaseUrl={baseUrl}
        apiBase={baseUrl}
        onNavigate={onNavigate ?? (() => {})}
      />
    </ErrorBoundary>
  );
}
