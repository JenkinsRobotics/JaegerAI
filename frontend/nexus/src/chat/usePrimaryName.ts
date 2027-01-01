import { useEffect, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';

export function usePrimaryName(gateway: Gateway) {
  const [name, setName] = useState('Jaeger');
  useEffect(() => {
    let revision = 0;
    const refresh = () => {
      const request = ++revision;
      void gateway.getIdentity?.().then(({ identity }) => {
        if (request === revision) setName(identity.ai_name?.trim() || 'Jaeger');
      }).catch(() => {});
    };
    refresh();
    window.addEventListener('nexus-identities-refresh', refresh);
    return () => {
      revision++;
      window.removeEventListener('nexus-identities-refresh', refresh);
    };
  }, [gateway]);
  return name;
}
