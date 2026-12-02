import type { PageDef } from "../registry";
import { CharacterPage } from "./CharacterPage";

export const page: PageDef = {
  id: "character",
  label: "Character",
  icon: "character",
  section: "library",
  order: 11,
  Page: CharacterPage,
};
