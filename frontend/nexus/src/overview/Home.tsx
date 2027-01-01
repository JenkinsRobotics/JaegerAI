import type { Gateway } from '../gateway/types.ts';
import type { RuntimeSnapshot } from '../runtime/types.ts';
import type { LiveVowels, Playing } from '../voice.ts';
import { AvatarSlate } from '../avatar-home/AvatarSlate.tsx';

export default function Home({
  section, gateway, inbox, alert,
  navigate,
  runtime,
  level,
  vowels,
  playing,
}: {
  section?: string; gateway: Gateway; inbox: number; alert: boolean;
  navigate: (id: string) => void;
  runtime?: RuntimeSnapshot;
  level?: () => number;
  vowels?: () => LiveVowels;
  playing?: () => Playing | null;
}) {
  return (
    <AvatarSlate initialProfiles={section === 'faces'} focusVoice={section === 'voice'}
      brief={section === 'brief' && <div className="jg-avatar-controls" aria-label="Daily brief">
        <button className="jg-avatar-mode-btn" onClick={() => navigate('inbox')}>Inbox · {inbox}</button>
        <button className="jg-avatar-mode-btn" onClick={() => navigate('work')}>Work</button>
        <button className="jg-avatar-mode-btn" onClick={() => navigate('automations')}>{alert ? 'Automation alerts' : 'Upcoming'}</button>
      </div>}
      gateway={gateway}
      navigate={navigate}
      runtime={runtime}
      level={level}
      vowels={vowels}
      playing={playing}
    />
  );
}
