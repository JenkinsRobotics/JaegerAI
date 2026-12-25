import { useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { standardSession, type StandardSession } from '../gateway/standard.ts';
import '../styles/layers.css';
import '../styles/tokens.css';
import '../styles/components-compat.css';
import '../chat/rail.css';
import '../chat/bar.css';
import '../chat/composer.css';
import '../chat/chat.css';
import { StandardChat } from './StandardChat.tsx';
import './standard.css';

function StandardApp() {
  const [session, setSession] = useState<StandardSession>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setNotice('');
    try {
      setSession(await standardSession(String(data.get('username')).trim(), String(data.get('password'))));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Sign in failed.');
    } finally { setBusy(false); }
  }
  if (session) return <StandardChat session={session} exit={(message = '') => {
    setSession(undefined);
    setNotice(message);
  }} />;
  return (
    <main className="nx-chat standard-login">
      <form className="standard-panel" onSubmit={login}>
        <img width="40" height="40" src="jaeger-mark.svg" alt="" />
        <h1>Sign in to Jaeger</h1>
        <label>Username<input name="username" required autoFocus autoCapitalize="none" autoComplete="username" /></label>
        <label>Password<input name="password" type="password" required maxLength={128} autoComplete="current-password" /></label>
        <button type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        {notice && <span role="status">{notice}</span>}
      </form>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<StandardApp />);
