import { Activity, Suspense, useCallback, useEffect, useState } from 'react';
import { NativeFeatureRoute } from '@jaeger/ui-features';
import { ErrorBoundary, parseSafeUrl } from '../ErrorBoundary';
import { GatewayBrowserPane } from './GatewayBrowser';
import { canonicalProductPageId, nativeProductRoute, productPage } from './registry';
import { MAIN_CHAT_SESSION_ID } from './UnifiedChatSidebar';

function resolveEffectiveTheme(theme?: string): 'dark' | 'light' {
  if (theme === 'dark' || theme === 'light') return theme;
  if (typeof document !== 'undefined') {
    const attr = document.documentElement.dataset.theme;
    if (attr === 'dark' || attr === 'light') return attr;
  }
  if (typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: light)').matches) {
    return 'light';
  }
  return 'dark';
}

const ALLOWED_INTERNAL_ROUTES = new Set([
  'chat',
  'tasks',
  'ai-chat',
  'ai-assignments',
  'ai-office',
  'ai-logs',
  'ai-roster',
  'ai-agents',
  'ai-work',
  'ai-goals',
  'ai-research',
  'ai-feed',
  'ai-creator',
  'ai-youtube',
  'ai-studio',
  'ai-media',
  'ai-memory',
  'ai-models',
  'ai-tools',
  'ai-skills',
  'ai-integrations',
  'ai-droid',
  'ai-live',
  'ai-settings',
]);

/** Existing JaegerAI feature modules mount natively in-process under Studio, sharing the Gateway directly. */
export function ProductPage({
  page,
  theme,
  onNavigate,
}: {
  page: string;
  theme?: string;
  onNavigate?: (page: string, draft?: string) => void;
}) {
  const feature = productPage(page);
  const canonicalPage = canonicalProductPageId(page);
  const [visited, setVisited] = useState<string[]>(() => (canonicalPage ? [canonicalPage] : []));
  const [browser, setBrowser] = useState<{ page: string; url: string }>();

  useEffect(() => {
    if (!canonicalPage) return;
    setVisited((prev) => (prev.includes(canonicalPage) ? prev : [...prev, canonicalPage]));
  }, [canonicalPage]);

  const handleNavigate = useCallback(
    (target: string, draft?: string) => {
      if (ALLOWED_INTERNAL_ROUTES.has(target)) {
        onNavigate?.(target, typeof draft === 'string' ? draft.slice(0, 16000) : undefined);
      }
    },
    [onNavigate],
  );

  const handleOpenBrowser = useCallback(
    (rawUrl: string) => {
      const url = parseSafeUrl(rawUrl);
      if (url && url.origin !== location.origin) {
        setBrowser({ page, url: url.href });
      }
    },
    [page],
  );

  if (!feature || !canonicalPage) return null;

  const effectiveTheme = resolveEffectiveTheme(theme);
  const bg = effectiveTheme === 'dark' ? '#0b0e14' : undefined;
  const activeBrowser = feature.path !== '/settings' && browser?.page === page ? browser : undefined;

  return (
    <section
      className="ai-feature ai-feature-native"
      aria-label={feature.title}
      data-page={page}
      style={{ display: 'flex', flexDirection: 'column', ...(bg ? { backgroundColor: bg } : {}) }}
    >
      {visited.map((visitedId) => {
        const descriptor = nativeProductRoute(visitedId);
        if (!descriptor) return null;
        const isActive = visitedId === canonicalPage;
        return (
          <Activity key={visitedId} mode={isActive ? 'visible' : 'hidden'}>
            <div style={{ flex: 1, minHeight: 0, height: '100%', display: 'flex', flexDirection: 'column' }}>
              <ErrorBoundary label={descriptor.title} resetKeys={[visitedId]}>
                <Suspense fallback={<p role="status" className="ai-loading">Opening {descriptor.title}…</p>}>
                  <NativeFeatureRoute
                    page={visitedId}
                    theme={effectiveTheme}
                    session={MAIN_CHAT_SESSION_ID}
                    onNavigate={handleNavigate}
                    onOpenBrowser={handleOpenBrowser}
                  />
                </Suspense>
              </ErrorBoundary>
            </div>
          </Activity>
        );
      })}
      {activeBrowser && (
        <ErrorBoundary label="Agent browser" resetKeys={[activeBrowser.url]}>
          <GatewayBrowserPane target={activeBrowser} onClose={() => setBrowser(undefined)} />
        </ErrorBoundary>
      )}
    </section>
  );
}
