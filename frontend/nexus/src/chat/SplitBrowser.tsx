import { createContext, useContext, useState, type ReactNode } from 'react';
import { SupervisedView } from '../browser/SupervisedView.tsx';
import { EdgeSheet } from './EdgeSheet.tsx';
import type { ChatPane } from './useChatPane.tsx';

const LocalBrowser = createContext<(() => void) | null>(null);
export const useLocalBrowser = () => useContext(LocalBrowser);

/** The shell's Workbench follows the primary session. A split child must never grant it access. */
export function SplitBrowser({ pane, children }: { pane: ChatPane; children: ReactNode }) {
  const { state, gateway, controller, group } = pane;
  const [openFor, setOpenFor] = useState<string | null>(null);
  const sid = state.sessionId;
  const request = state.browserRequest;
  const label = group.activeAgentName + ' browser';
  const show = () => setOpenFor(sid);
  return <LocalBrowser.Provider value={show}>
    {request && <div className="jg-watch-row">
      <button className="jg-popout-btn" type="button" onClick={show}>Review {label} request</button>
    </div>}
    {children}
    {sid && sid === openFor && <EdgeSheet label={label} close={() => setOpenFor(null)}>
      <strong>{label}</strong>
      <SupervisedView key={sid} gateway={gateway} sessionId={sid} requestedUrl={request?.url ?? null}
        requestSeq={request?.actionId}
        onHandled={id => controller.browserHandled(sid, id)} />
    </EdgeSheet>}
  </LocalBrowser.Provider>;
}
