// Default Home destination — renders the full-screen Avatar Home slate (Workstream H).
// Preserves the exact default export signature so main.tsx requires zero edits.
// Previous work-brief Home archived at docs/archive/home-overview/Home.tsx.archive;
// attention items and assignments live in Workstream D (chat/roster/RosterAttention.tsx).

import type { Gateway } from '../gateway/types.ts';
import type { RuntimeSnapshot } from '../runtime/types.ts';
import type { LiveVowels, Playing } from '../voice.ts';
import { AvatarSlate } from '../avatar-home/AvatarSlate.tsx';

export default function Home({
  gateway,
  navigate,
  runtime,
  level,
  vowels,
  playing,
}: {
  gateway: Gateway;
  navigate: (id: string) => void;
  runtime?: RuntimeSnapshot;
  level?: () => number;
  vowels?: () => LiveVowels;
  playing?: () => Playing | null;
}) {
  return (
    <AvatarSlate
      gateway={gateway}
      navigate={navigate}
      runtime={runtime}
      level={level}
      vowels={vowels}
      playing={playing}
    />
  );
}
