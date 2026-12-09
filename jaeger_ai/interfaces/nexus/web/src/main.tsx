import '@jaeger/ui-kit/tokens.css';
import '@jaeger/ui-kit/glass.css';
import '@jaeger/ui-kit/adaptive.css';
import { useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { JaegerApp, NativeFeatureRoute, type WorkspaceView } from '@jaeger/ui-features';
import { ErrorBoundary } from '@jaeger/ui-kit';
import './aether-tokens.css';
import './app.css';
import './chat-focus.css';
import './foundation.css';

const params = new URLSearchParams(location.search);
if (params.has('foundation')) document.documentElement.dataset.foundation = 'true';

const VIEW_MAP: Record<string, WorkspaceView> = {
  chat: 'chat',
  office: 'office',
  assignments: 'tasks',
  tasks: 'tasks',
  goals: 'goals',
  logs: 'logs' as WorkspaceView,
  droid: 'droid',
  models: 'models',
  memory: 'memory',
  tools: 'tools',
  skills: 'skills',
  integrations: 'integrations',
  settings: 'settings',
};

const FOUNDATION_PAGES = new Set(['office', 'assignments', 'logs']);

function applyAppearance() {
  const get = (key: string) => localStorage.getItem('jaeger.webui.' + key) || '';
  const root = document.documentElement;
  const q = new URLSearchParams(location.search);
  const hostTheme = q.has('foundation') ? q.get('theme') : null;
  const mode = hostTheme === 'dark' ? 'Dark' : hostTheme === 'light' ? 'Light' : hostTheme === 'system' ? 'System' : get('mode') || 'System';
  const isLight = mode === 'Light' || (mode === 'System' && matchMedia('(prefers-color-scheme: light)').matches);
  root.dataset.light = String(isLight);
  root.dataset.theme = isLight ? 'light' : 'dark';
  root.style.colorScheme = isLight ? 'light' : 'dark';
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.setAttribute('content', isLight ? '#e9edf3' : '#111722');
}

function NexusCompatApp() {
  useEffect(() => {
    const scheme = matchMedia('(prefers-color-scheme: light)');
    applyAppearance();
    scheme.addEventListener('change', applyAppearance);
    window.addEventListener('storage', applyAppearance);
    return () => {
      scheme.removeEventListener('change', applyAppearance);
      window.removeEventListener('storage', applyAppearance);
    };
  }, []);

  const viewParam = (params.get('view') || '').toLowerCase();
  const isFoundation = params.has('foundation') && FOUNDATION_PAGES.has(viewParam);
  if (isFoundation || viewParam === 'office' || viewParam === 'assignments' || viewParam === 'logs') {
    const pageId = viewParam === 'office' ? 'ai-office' : viewParam === 'assignments' ? 'ai-assignments' : 'ai-logs';
    const hostTheme = params.get('theme');
    const dark = hostTheme === 'dark' || (hostTheme !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches);
    return (
      <main className={isFoundation ? 'foundation-view' : undefined} data-theme={dark ? 'dark' : 'light'}>
        <NativeFeatureRoute
          page={pageId}
          theme={dark ? 'dark' : 'light'}
          workspaceBaseUrl=""
          apiBase=""
          onNavigate={(page: string, draft?: string) => {
            if (isFoundation && window.parent !== window) {
              window.parent.postMessage({ type: 'jaeger-ai-navigate', page, draft }, location.origin);
            } else {
              location.hash = page.startsWith('#') ? page.slice(1) : page;
            }
          }}
        />
      </main>
    );
  }

  const pill = location.hash === '#pill';
  if (pill) {
    return (
      <div className="pill-app">
        <JaegerApp baseUrl="" initialView="chat" syncUrl={false} />
      </div>
    );
  }

  return <JaegerApp baseUrl="" initialView={VIEW_MAP[viewParam]} />;
}

createRoot(document.getElementById('root')!).render(
  <ErrorBoundary label="Jaeger Nexus">
    <NexusCompatApp />
  </ErrorBoundary>,
);
