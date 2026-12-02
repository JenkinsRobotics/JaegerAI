import { call } from "../../api";

export type Character = {
  name?: string;
  description?: string;
  author?: string;
  license?: string;
  identity?: Record<string, string>;
  prompt?: {
    soul?: string;
    backstory?: string;
    custom_instructions?: string;
    speech_patterns?: string[];
  };
  traits?: Record<string, Record<string, number>>;
  lore?: Record<string, string[]>;
  [key: string]: unknown;
};
export type Document = {
  schema: string;
  avatar: string;
  name: string;
  version: string;
  description?: string;
  default_profile: string | null;
  default_representation: string | null;
  profiles: Record<
    string,
    { character: Character; card?: string; source?: string }
  >;
  representations: Record<
    string,
    {
      name?: string;
      format: string;
      root: string;
      presentation: Record<string, unknown>;
    }
  >;
  sources: Record<string, unknown>;
};
export type DocumentReply = {
  document: Document;
  revision: string;
  chat_supported: boolean;
};
export const loadDocument = (pack: string) =>
  call<DocumentReply>(`packs/${pack}/document`);
export const saveDocument = (
  pack: string,
  document: Document,
  revision: string,
) => call<DocumentReply>(`packs/${pack}/document`, { document, revision });
export const checkDocument = (
  pack: string,
  document: Document,
  revision: string,
) => call<DocumentReply>(`packs/${pack}/check`, { document, revision });
export const applyPersona = (
  pack: string,
  profile: string,
  revision: string,
  voice: boolean,
) => call(`packs/${pack}/persona`, { profile, revision, voice });
export const label = (key: string) =>
  key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
