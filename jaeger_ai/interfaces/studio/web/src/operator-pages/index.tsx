import { AppearancePage } from './AppearancePage';
import { DevicePage } from './DevicePage';
import { HelpersPage } from './HelpersPage';
import { InstructionsPage } from './InstructionsPage';
import { IntegrationsPage } from './IntegrationsPage';
import { MemoryPage } from './MemoryPage';
import { MenubarPage } from './MenubarPage';
import { ModelsPage } from './ModelsPage';
import { IdentityPage } from './IdentityPage';
import { SkillsPage } from './SkillsPage';
import { ToolsPage } from './ToolsPage';
import type { PageProps } from './usePageControls';
import { VoicePage } from './VoicePage';
const pages = { 'models': ModelsPage, 'device': DevicePage, 'memory': MemoryPage, 'tools': ToolsPage, 'skills': SkillsPage, 'integrations': IntegrationsPage, 'voice': VoicePage, 'settings': IdentityPage, 'instructions': InstructionsPage, 'helpers': HelpersPage, 'appearance': AppearancePage, 'menubar': MenubarPage };
export function operatorPage(page: string, props: PageProps) { const Page = pages[page as keyof typeof pages]; return Page ? <Page {...props} /> : null; }
