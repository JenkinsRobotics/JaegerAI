import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Pin, PinOff } from 'lucide-react';
import { DestinationMenu, type MenuProps } from './DestinationMenu.tsx';
import { sections } from '../registry/sections.ts';
import { findDestination } from '../registry/destinations.ts';
import { EdgeSheet } from '../chat/EdgeSheet.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import { TabBar } from '../ui/TabBar.tsx';
import { workKey, type Workspace } from '../work/workNavigation.ts';

type Props = MenuProps & {
  state: Workspace;
  foreground: boolean;
  toggleRequest?: number;
  onFocus: (key: string) => void;
  onClose: (key: string) => void;
  children: ReactNode;
};

export function DestinationRail({ state, foreground, toggleRequest, onFocus, onClose, children, ...menu }: Props) {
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

  const page = sections[state.section].page;
  const rail = <DestinationMenu key={page} {...menu} section={state.section} dismiss={() => {
    if (drawer) { setDrawer(false); toggle.current?.focus(); }
  }} />;
  const item = state.items.find(row => workKey(row) === state.active);
  const pinned = menu.folders.pins.some(row => workKey(row) === state.active);
  const name = findDestination(page)!.label.toLowerCase() + ' navigation';
  const label = (visible ? 'Hide ' : 'Open ') + name;
  return (
    <div ref={root} hidden={!foreground} className="jg-wb jg-work-space">
      {foreground && visible && (wide ? (
        <div className="jg-wb-session-col nx-session-column">
          <div className="nx-chat nx-session-host">{rail}</div>
        </div>
      ) : (
        <EdgeSheet left label={name} close={() => setDrawer(false)}>{rail}</EdgeSheet>
      ))}
      <div className="jg-work-shell jg-artifacts">
        <header className="jg-work-header" data-window-drag="">
          {!state.active && <strong>{sections[state.section].title}</strong>}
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
          {item && ['asset', 'project', 'page', 'studio'].includes(item.kind) && (
            <button type="button" className="nx-open-rail" onClick={() => menu.folders.pin(item)}
              aria-label={pinned ? 'Unpin from sidebar' : 'Pin to sidebar'} aria-pressed={pinned}>
              {pinned ? <PinOff size={16} /> : <Pin size={16} />}
            </button>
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
