// About: the installed version and what Jaeger AI does, as a row of feature cards.
import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { Icon } from '../app-shell/AppShell';
import { SettingsPage } from '../SettingsPage';
import { FEATURES } from './features';
import './about.css';

type Build = { version: string; repository: string; releases: string; branch?: string; commit?: string };

export function About() {
  const [error,setError]=useState('');
  const [build, setBuild] = useState<Build>(), row = useRef<HTMLDivElement>(null);
  useEffect(() => { api<Build>('/api/updates').then(setBuild, e => setError(String(e))); }, []);
  const turn = (by: number) => row.current?.scrollBy({ left: by * row.current.clientWidth * .8, behavior: 'smooth' });
  return (
    <SettingsPage title="About" hint="Jaeger AI by Jenkins Robotics.">
      {error&&<p role="alert">{error}</p>}
      <section className="settings-section">
        <div className="setting-row"><b>Version</b><span>{build?.version ?? '…'}</span></div>
        <div className="setting-row"><b>Channel</b><span>{build ? build.branch || 'Installed package' : '…'}</span></div>
        {build?.commit ? <div className="setting-row"><b>Commit</b><span>{build.commit.slice(0, 12)}</span></div> : null}
        {build?.repository ? <div className="setting-row"><b>Source</b><a href={build.repository} target="_blank" rel="noreferrer">{build.repository.replace(/^https?:\/\//, '')}</a></div> : null}
      </section>
      <section className="about-new" aria-label="Key features">
        <header><div><h2>Key features</h2><p>What Jaeger AI does today, and what is coming next.</p></div>
          <span><button aria-label="Earlier features" onClick={() => turn(-1)}>‹</button><button aria-label="More features" onClick={() => turn(1)}>›</button></span></header>
        <div className="about-cards" ref={row} tabIndex={0}>{FEATURES.map(f => (
          <article key={f.title} className={f.status === 'Welcome' ? 'about-card welcome' : 'about-card'}>
            <div><small>{f.status}</small><h3>{f.title}</h3><p>{f.text}</p></div>
            <div className="about-art" style={{ background: f.tint }}><Icon name={f.icon} /></div>
          </article>))}
        </div>
      </section>
    </SettingsPage>
  );
}
