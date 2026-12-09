export type CapabilityRow = { name: string; security_verdict?: string };

export type ComposerCapability = {
  id: string;
  label: string;
  description: string;
  tools?: string[];
  skills?: string[];
  instruction?: string;
};

const DEFINITIONS: Omit<ComposerCapability, "instruction">[] = [
  { id: "image", label: "Create image", description: "Generate or edit an image", tools: ["imagegen", "generate_image", "edit_image", "image_generate"], skills: ["imagegen", "image-generation"] },
  { id: "web", label: "Web search", description: "Find current information online", tools: ["web_search"] },
  { id: "research", label: "Deep research", description: "Run multi-source research", tools: ["deep_research"], skills: ["deep-research"] },
  { id: "documents", label: "Documents", description: "Create and edit documents", tools: ["create_document", "edit_document"], skills: ["documents", "docx"] },
  { id: "pdf", label: "PDF", description: "Read, create, and verify PDFs", tools: ["read_pdf", "create_pdf", "edit_pdf"], skills: ["pdf"] },
  { id: "spreadsheets", label: "Spreadsheets", description: "Create and edit workbooks", tools: ["create_spreadsheet", "edit_spreadsheet"], skills: ["spreadsheets", "xlsx"] },
  { id: "presentations", label: "Presentations", description: "Create and edit slide decks", tools: ["create_presentation", "edit_presentation"], skills: ["presentations", "pptx"] },
  { id: "templates", label: "Template Creator", description: "Make a reusable template from a reference", tools: ["create_template", "template_creator"], skills: ["template-creator"] },
];

export function resolveComposerCapabilities(tools: CapabilityRow[], skills: CapabilityRow[]): ComposerCapability[] {
  return DEFINITIONS.map((def) => {
    const tool = tools.find(
      (t) =>
        /^[a-zA-Z0-9_-]+$/.test(t.name) &&
        def.tools?.some((name) => t.name === name || (/^mcp__/.test(t.name) && t.name.endsWith(`__${name}`))),
    );
    const skill = skills.find(
      (s) => ["safe", "verified_local"].includes(s.security_verdict || "") && def.skills?.includes(s.name),
    );
    const instruction = tool
      ? `Use the ${tool.name} tool for this request.`
      : skill
        ? `Follow the installed ${skill.name} skill for this request.`
        : undefined;
    return { ...def, instruction };
  });
}

export async function experiencePost<T = Record<string, unknown>>(
  experienceBase: string,
  path: string,
  body: object,
): Promise<T> {
  const res = await fetch(`${experienceBase}/${path}`, {
    method: "POST",
    headers: { "X-Jaeger": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((json as { error?: string }).error || `HTTP ${res.status}`);
  return json as T;
}

export async function resetStageTopic(apiBase: string, session: string): Promise<number> {
  const path = `${apiBase}/v1/sessions/${encodeURIComponent(session)}`;
  const queueRes = await fetch(`${path}/queue`, { cache: "no-store" });
  const queueData = await queueRes.json().catch(() => ({}));
  if (!queueRes.ok) throw new Error(queueData.error || `HTTP ${queueRes.status}`);
  if (queueData.active || queueData.queue?.length) {
    throw new Error("Wait for the current work to finish before starting a new topic.");
  }
  const resetRes = await fetch(`${path}/reset`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "ui_new_topic" }),
  });
  const result = await resetRes.json().catch(() => ({}));
  if (!resetRes.ok) throw new Error(result.error || `HTTP ${resetRes.status}`);
  if (
    result.ok !== true ||
    result.session_id !== session ||
    !Number.isSafeInteger(result.context_reset_after_id) ||
    result.context_reset_after_id < 0
  ) {
    throw new Error("The Gateway did not confirm the new topic.");
  }
  return result.context_reset_after_id as number;
}
