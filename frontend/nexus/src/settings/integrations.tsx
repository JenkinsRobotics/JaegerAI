import type { TabProps } from './shared.ts';
import { Glyph } from './Glyph.tsx';
import NavConnections from '../destinations/connections.tsx';
import { AdaptersSection } from '../destinations/agents-manage/AdaptersSection.tsx';

export default function Integrations({ gateway, open }: TabProps) {
  return (
    <section>
      <h2>Integrations &amp; Connections</h2>
      <div className="ns-card">
        <button type="button" className="ns-row" onClick={() => open('providers')}>
          <Glyph name="zap" />
          <span><strong>Providers &amp; API Keys</strong><small>Model accounts, OAuth sessions, and API keys</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('connectors')}>
          <Glyph name="plug" />
          <span><strong>MCP Connectors</strong><small>Manage Model Context Protocol servers and per-tool policies</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('pairing')}>
          <Glyph name="users" />
          <span><strong>Channel Pairing</strong><small>Approve external senders and messaging channels</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('mail-steward')}>
          <Glyph name="archive" />
          <span><strong>Automated Email Management</strong><small>Apple Mail rules, cadence, and caps</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('vault')}>
          <Glyph name="settings-cog" />
          <span><strong>Credential Vault</strong><small>Encrypted secrets and scoped credential requests</small></span>
          <Glyph name="chevron-right" />
        </button>
      </div>

      <h2>Connected Services</h2>
      <div className="ns-card" style={{ padding: 8 }}>
        <NavConnections
          gateway={gateway}
          go={(dest) => {
            if (dest.startsWith('settings:')) open(dest.slice('settings:'.length));
            else open(dest);
          }}
          back={() => open('home')}
        />
      </div>

      <div className="ns-card" style={{ padding: 12, marginTop: 12 }}>
        <AdaptersSection gateway={gateway} />
      </div>
    </section>
  );
}
