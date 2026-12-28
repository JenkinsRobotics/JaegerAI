// Click action for the Chat machine-status badge (BUG-020).
// Opens the live StatusSheet through the global jaeger:open-status event,
// focused on the machines section. Settings › Machines stays available from Settings.

import { openStatusSheet } from '../status/statusEvents.ts';

export function openChatMachineStatusSheet(): void {
  openStatusSheet({ section: 'machines' });
}
