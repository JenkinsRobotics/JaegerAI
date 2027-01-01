import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import {
  Activity, Briefcase, Clock, FileText, FolderKanban, Inbox, Layers, ListChecks,
  Radio, ShieldCheck,
} from 'lucide-react';
import { RailFrame } from '../chat/ChatSurface.tsx';
import { EdgeSheet } from '../chat/EdgeSheet.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import { TabBar } from '../ui/TabBar.tsx';
import { workKey, workSections, type Workspace, type WorkSection } from './workNavigation.ts';

const groups = [
  ['Artifacts', ['artifacts', 'library']],
  ['Work', ['plans', 'board', 'live', 'jobs']],
  ['Automation', ['routines', 'inbox', 'activity', 'autonomy']],
] as const;
const icons = {
  artifacts: Layers, library: FileText, plans: FolderKanban, board: Briefcase, live: Radio,
  jobs: ListChecks, routines: Clock, inbox: Inbox, activity: Activity, autonomy: ShieldCheck,
};

type Props = {
  state: Workspace;
  foreground: boolean;
  toggleRequest?: number;
  onBrowse: (section: WorkSection) => void;
  onFocus: (key: string) => void;
  onClose: (key: string) => void;
  children: ReactNode;
};

export function WorkRail({ state, foreground, toggleRequest, onBrowse, onFocus, onClose, children }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const [wide, setWide] = useState(false);
  const [folded, setFolded] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const visible = wide ? !folded : drawer;
  const request = useRef(toggleRequest);

  useLayoutEffect(() => {
    const el = root.current!;
    const resize = () => {
      const dock = el.clientWidth >= 840;
      setWide(dock);
      if (dock || !el.clientWidth) setDrawer(false);
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  function toggleRail() {
    if (wide) setFolded(old => !old);
    else setDrawer(old => !old);
  }

  useLayoutEffect(() => {
    if (request.current === toggleRequest) return;
    request.current = toggleRequest;
    toggleRail();
  }, [toggleRequest, wide]);

  function select(section: WorkSection) {
    if (drawer) {
      setDrawer(false);
      toggle.current?.focus();
    }
    onBrowse(section);
  }

  const rail = (
    <RailFrame title="Artifacts">
      <nav className="jg-work-sections" aria-label="Work navigation">
        {groups.map(([group, sections]) => (
          <section key={group} aria-label={group}>
            {group !== 'Artifacts' && <h2>{group}</h2>}
            {sections.map(section => {
              const Icon = icons[section];
              return (
                <button key={section} type="button" onClick={() => select(section)}
                  aria-current={state.section === section ? 'page' : undefined}>
                  <Icon size={16} strokeWidth={1.7} aria-hidden="true" />
                  {workSections[section]}
                </button>
              );
            })}
          </section>
        ))}
      </nav>
    </RailFrame>
  );

  const label = visible ? 'Hide work navigation' : 'Open work navigation';
  return (
    <div ref={root} hidden={!foreground} className="jg-wb jg-work-space">
      {foreground && visible && (wide ? (
        <div className="jg-wb-session-col nx-session-column">
          <div className="nx-chat nx-session-host">{rail}</div>
        </div>
      ) : (
        <EdgeSheet left label="work navigation" close={() => setDrawer(false)}>{rail}</EdgeSheet>
      ))}
      <div className="jg-work-shell jg-artifacts">
        <header className="jg-work-header" data-window-drag="">
          {!state.active && <strong>{workSections[state.section]}</strong>}
          {state.items.length > 0 && (
            <div className="nx-session-tabs" data-zone-tabstrip="">
              <TabBar revealActive ariaLabel="Open work" active={state.active ?? ''}
                tabs={state.items.map(item => ({
                  id: workKey(item), label: item.label, title: item.label, canClose: true,
                  closeLabel: 'Close tab ' + item.label,
                }))}
                onSelect={onFocus}
                onClose={key => {
                  onClose(key);
                  requestAnimationFrame(() => {
                    const selected = root.current?.querySelector<HTMLButtonElement>('.jg-work-header [aria-selected=true]');
                    (selected ?? toggle.current)?.focus();
                  });
                }} />
            </div>
          )}
          <button ref={toggle} type="button" className="nx-open-rail" aria-expanded={visible}
            aria-label={label} title={label} onClick={toggleRail}>
            <FooterIcon name={visible ? 'arrow-bar-left' : 'arrow-bar-right'} />
          </button>
        </header>
        {children}
      </div>
    </div>
  );
}
