/** Mount Gateway-owned Office surfaces without starting the legacy chat UI. */
import { LiveOffice } from './LiveOffice';
import { Work } from './Work';
import { Logs } from './Logs';

const pages = ['office', 'assignments', 'logs'] as const;
export function foundationView(search: string) {
  const params = new URLSearchParams(search);
  const view = params.get('view');
  return params.has('foundation') && pages.includes(view as typeof pages[number]) ? view : null;
}
function navigate(page: string, draft?: string) {
  window.parent.postMessage({ type: 'jaeger-ai-navigate', page, draft }, location.origin);
}
export function FoundationView({ view }: { view: string }) {
  const query = new URLSearchParams(location.search);
  const theme = query.get('theme');
  const dark = theme === 'dark' || (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  return <main className="foundation-view" data-theme={dark ? 'dark' : 'light'}>
    {view === 'office' ? <LiveOffice onOpenChat={() => navigate('chat')}
      onOpenWork={() => navigate('ai-assignments')} onOpenLogs={() => navigate('ai-logs')} />
      : view === 'logs' ? <Logs onOpenOfficeWork={() => navigate('ai-assignments')} />
      : <Work jobSession={query.get('job_session') || undefined} canJump={() => false} onJump={() => navigate('ai-chat')}
          onCoachDraft={text => navigate('chat', text)} />}
  </main>;
}
