/** Shared catalog and activation for the library and Character page. */
import { useCallback, useEffect, useRef, useState } from "react";
import { call, Refused, said } from "./api";
import type { SettingsReply } from "./avatar";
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
  const currentRead = useRef<AbortController | null>(null);
  const activating = useRef(false);
  const activationRevision = useRef(0);

  const refresh = useCallback(async () => {
    currentRead.current?.abort();
    const controller = new AbortController();
    currentRead.current = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]);
    const revision = activationRevision.current;
    const errors: string[] = [];

    async function load<T>(request: Promise<T>, apply: (data: T) => void) {
      try {
        const data = await request;
        if (!controller.signal.aborted) apply(data);
      } catch (error) {
        if (controller.signal.aborted || activating.current || activationRevision.current !== revision) return;
        errors.push(said(error));
        setNote(errors.join(" · "));
      }
    }

    const catalog = Promise.all([
      load(packs(signal), data => {
        if (!Array.isArray(data)) throw new Refused("Avatar pack catalog is unavailable.");
        setRows(data);
      }),
      load(looks(signal), data => {
        if (!Array.isArray(data)) throw new Refused("Avatar looks are unavailable.");
        setLooks(data);
      }),
    ]).then(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    const config = load(call<SettingsReply>("settings", undefined, signal), data => {
      if (activationRevision.current !== revision) return;
      if (!data.settings) throw new Refused(data.error || "Avatar settings are unavailable.");
      setDefaultAvatar(data.default_avatar ?? "");
      setDefaultProfile(data.default_profile ?? "");
      setSelectedProfile(data.selected_profile ?? "");
      setWorn(data.selected_avatar ?? data.active_avatar ?? data.settings.player?.avatar ?? "");
    });
    await Promise.all([catalog, config]);
  }, []);
  useEffect(() => {
    void refresh();
    return () => currentRead.current?.abort();
  }, [refresh]);
  const activate: ActivateAvatar = async (look, options = {}) => {
    if (activating.current) return;
    activating.current = true;
    setChanging(true);
    setNote("Activating avatar…");
    try {
      const selected = await call<{ profile?: string }>(
        `packs/${look.pack}/activate`,
        { look: look.key, ...options },
      );
      const name = `${look.pack}/${look.key}`;
      activationRevision.current++;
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
      activating.current = false;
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
