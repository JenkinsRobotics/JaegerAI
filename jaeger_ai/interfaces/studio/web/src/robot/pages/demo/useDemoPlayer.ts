// The demo page's one virtual player: opened for the chosen look, refreshed while it loads, closed when the look
// changes or the page is left. It is a body of its own and never the avatar the agent wears.
import { useEffect, useState } from 'react';
import { said } from '../../api.ts';
import { closePlayer, openPlayer, players, type Player } from '../../players.ts';

export function useDemoPlayer(look: string, size: number): { player: Player | null; note: string } {
  const [player, setPlayer] = useState<Player | null>(null), [note, setNote] = useState('');
  useEffect(() => {
    setPlayer(null); setNote('');
    if (!look) return;
    let gone = false, id = '';
    openPlayer(look, size).then(p => {
      if (gone) return void closePlayer(p.id).catch(() => undefined);
      id = p.id; setPlayer(p);
    }, e => { if (!gone) setNote(said(e)); });
    // What a look offers and its status arrive after its page has loaded.
    const timer = setInterval(() => { if (id) players().then(all => { const mine = all.find(p => p.id === id); if (mine && !gone) setPlayer(mine); }, () => undefined); }, 1500);
    return () => { gone = true; clearInterval(timer); if (id) closePlayer(id).catch(() => undefined); };
  }, [look, size]);
  return { player, note };
}
