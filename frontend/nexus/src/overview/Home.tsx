// Default Home destination — renders the full-screen Avatar Home slate (Workstream H).
// Preserves the exact default export signature so main.tsx requires zero edits.
// Previous work-brief Home archived at docs/archive/home-overview/Home.tsx.archive;
// attention items and assignments live in Workstream D (chat/roster/RosterAttention.tsx).

import type { Gateway } from '../gateway/types.ts';
import { AvatarSlate } from '../avatar-home/AvatarSlate.tsx';

export default function Home({
  gateway,
  navigate,
}: {
  gateway: Gateway;
  navigate: (id: string) => void;
}) {
  return <AvatarSlate gateway={gateway} navigate={navigate} />;
}
