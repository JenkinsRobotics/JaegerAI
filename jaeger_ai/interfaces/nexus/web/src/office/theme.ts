export type OfficeTheme = 'studio' | 'observatory';

export const OFFICE_THEMES = {
  studio: { label: 'Studio', overview: './office/hq-floorplan.jpg' },
  observatory: { label: 'Observatory Command', overview: './office/themes/observatory/command-office.jpg' },
} as const;

export const ARCHIVIST_FRAME = './office/themes/observatory/officer-lineup.jpg';

export function officeThemeOf(value: string | null): OfficeTheme {
  return value === 'observatory' ? 'observatory' : 'studio';
}

// The first theme skin belongs to the existing Researcher desk. No new agent,
// identity, task owner, behavior rules or routing coordinates are introduced.
export function hasObservatoryOfficer(theme: OfficeTheme, botId: string) {
  return theme === 'observatory' && botId === 'researcher';
}
