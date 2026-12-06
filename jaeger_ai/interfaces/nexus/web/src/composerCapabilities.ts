type Row = { name: string; security_verdict?: string };
type Definition = { id: string; label: string; description: string; tools?: string[]; skills?: string[] };

const definitions: Definition[] = [
  { id: 'image', label: 'Create image', description: 'Generate or edit an image', tools: ['imagegen', 'generate_image', 'edit_image', 'image_generate'], skills: ['imagegen', 'image-generation'] },
  { id: 'web', label: 'Web search', description: 'Find current information online', tools: ['web_search'] },
  { id: 'research', label: 'Deep research', description: 'Run multi-source research', tools: ['deep_research'], skills: ['deep-research'] },
  { id: 'documents', label: 'Documents', description: 'Create and edit documents', tools: ['create_document', 'edit_document'], skills: ['documents', 'docx'] },
  { id: 'pdf', label: 'PDF', description: 'Read, create, and verify PDFs', tools: ['read_pdf', 'create_pdf', 'edit_pdf'], skills: ['pdf'] },
  { id: 'spreadsheets', label: 'Spreadsheets', description: 'Create and edit workbooks', tools: ['create_spreadsheet', 'edit_spreadsheet'], skills: ['spreadsheets', 'xlsx'] },
  { id: 'presentations', label: 'Presentations', description: 'Create and edit slide decks', tools: ['create_presentation', 'edit_presentation'], skills: ['presentations', 'pptx'] },
  { id: 'templates', label: 'Template Creator', description: 'Make a reusable template from a reference', tools: ['create_template', 'template_creator'], skills: ['template-creator'] },
];

export type Capability = Definition & { instruction?: string };

export function composerCapabilities(tools: Row[], skills: Row[]): Capability[] {
  return definitions.map(def => {
    // Discovery comes from the Gateway. Labels are a UI vocabulary, not claims that providers are installed.
    const tool = tools.find(t => /^[a-zA-Z0-9_-]+$/.test(t.name) &&
      def.tools?.some(name => t.name === name || (/^mcp__/.test(t.name) && t.name.endsWith('__' + name))));
    const skill = skills.find(s => ['safe', 'verified_local'].includes(s.security_verdict || '') && def.skills?.includes(s.name));
    const instruction = tool ? `Use the ${tool.name} tool for this request.`
      : skill ? `Follow the installed ${skill.name} skill for this request.` : undefined;
    return { ...def, instruction };
  });
}
