/** Shared catalog and activation for the library and Character page. */
import { useCallback, useEffect, useState } from "react";
import { call, said } from "./api";
import { settings } from "./avatar";
import { packs, shelve, type Pack } from "./packs";
import { looks, type Look } from "./players";

export type AvatarChoice = { pack: string; key: string };
export type ActivateAvatar = (
  look: AvatarChoice,
  options?: { profile?: string; make_default?: boolean; revision?: string },
) => Promise<void>;
export const CHARACTER_PACK = "avatar-character-pack";
export const rememberedCharacter = () =>
  localStorage.getItem(CHARACTER_PACK) || "";
export const rememberCharacter = (pack: string) =>
  localStorage.setItem(CHARACTER_PACK, pack);

export function usePackLibrary() {
  const [rows, setRows] = useState<Pack[]>([]),
    [appearances, setLooks] = useState<Look[]>([]);
  const [worn, setWorn] = useState(""),
    [selectedProfile, setSelectedProfile] = useState(""),
    [defaultAvatar, setDefaultAvatar] = useState(""),
    [defaultProfile, setDefaultProfile] = useState(""),
    [note, setNote] = useState(""),
    [changing, setChanging] = useState(false),
    [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    const results = await Promise.allSettled([packs(), looks(), settings()]);
    const [catalog, rendered, config] = results;
    if (catalog.status === "fulfilled") setRows(catalog.value);
    if (rendered.status === "fulfilled") setLooks(rendered.value);
    if (config.status === "fulfilled") {
      setDefaultAvatar(config.value.default_avatar ?? "");
      setDefaultProfile(config.value.default_profile ?? "");
      setSelectedProfile(config.value.selected_profile ?? "");
      setWorn(
        config.value.selected_avatar ??
          config.value.active_avatar ??
          config.value.settings.player.avatar ??
          "",
      );
    }
    const errors = results.filter((r) => r.status === "rejected");
    if (errors.length) setNote(errors.map((r) => said(r.reason)).join(" · "));
    setLoading(false);
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  const activate: ActivateAvatar = async (look, options = {}) => {
    setChanging(true);
    setNote("Activating avatar…");
    try {
      const selected = await call<{ profile?: string }>(
        `packs/${look.pack}/activate`,
        { look: look.key, ...options },
      );
      const name = `${look.pack}/${look.key}`;
      setWorn(name);
      const profile = selected.profile ?? options.profile ?? "";
      setSelectedProfile(profile);
      if (options.make_default) {
        setDefaultAvatar(name);
        setDefaultProfile(profile);
      }
      setNote(
        `${name} is active${options.make_default ? " and saved as your startup default" : " for this session"}. Character, traits, preferred voice and appearance follow this pack.`,
      );
    } catch (e) {
      setNote(said(e));
    } finally {
      setChanging(false);
    }
  };
  return {
    shelf: shelve(rows, appearances),
    worn,
    selectedProfile,
    defaultAvatar,
    defaultProfile,
    note,
    changing,
    loading,
    refresh,
    activate,
  };
}
