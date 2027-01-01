import { useEffect, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';
import type { CreatedArtifactItem } from '../work/artifactsModel.ts';
import { Diagram, DiagramDialog } from './Diagram.tsx';

export function SavedDiagram({gateway, asset, close}: {
  gateway: Gateway;
  asset: CreatedArtifactItem;
  close: () => void;
}) {
  const [source, setSource] = useState<string | null>();
  useEffect(() => {
    let active = true;
    const {id, sessionId} = asset;
    async function load() {
      try {
        const data = await gateway.destinations?.read('library', {id, sessionId, preview: 'diagram'});
        if (active) setSource(typeof data?.text === 'string' && data.text ? data.text : null);
      } catch {
        if (active) setSource(null);
      }
    }
    void load();
    return () => {active = false;};
  }, [gateway, asset]);
  return <DiagramDialog close={close}>
    {source ? <Diagram source={source} name={asset.id} expanded />
      : <p role="status" className="jg-diagram-note">{source === null
        ? 'Diagram unavailable. Close this view and refresh the library.' : 'Opening diagram…'}</p>}
  </DiagramDialog>;
}
