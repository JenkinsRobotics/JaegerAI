import { useEffect, useState } from "react";
import {
  rememberCharacter,
  rememberedCharacter,
  usePackLibrary,
} from "../../usePackLibrary";
import { CharacterWorkspace } from "./CharacterWorkspace";

export function CharacterPage() {
  const {
    shelf,
    worn,
    selectedProfile,
    defaultAvatar,
    defaultProfile,
    note,
    changing,
    loading,
    refresh,
    activate,
  } = usePackLibrary();
  const [chosen, setChosen] = useState(rememberedCharacter);
  const pack =
    shelf.find((p) => p.pack === chosen) ??
    shelf.find((p) => p.pack === worn.split("/")[0]) ??
    shelf[0];
  useEffect(() => {
    if (!loading && pack) rememberCharacter(pack.pack);
  }, [loading, pack?.pack]);
  if (loading) return <p className="character-empty">Loading characters…</p>;
  if (!pack)
    return (
      <p className="character-empty" role="status">
        {note || "No avatar packs are available in this library."}
      </p>
    );
  return (
    <CharacterWorkspace
      key={pack.pack}
      pack={pack}
      worn={worn}
      selectedProfile={selectedProfile}
      defaultAvatar={defaultAvatar}
      defaultProfile={defaultProfile}
      changing={changing}
      activationNote={note}
      activate={activate}
      refresh={refresh}
      selector={
        <label className="character-picker">
          Avatar
          <select
            aria-label="Choose character"
            value={pack.pack}
            onChange={(e) => {
              rememberCharacter(e.target.value);
              setChosen(e.target.value);
            }}
          >
            {shelf.map((p) => (
              <option key={p.pack} value={p.pack}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      }
    />
  );
}
