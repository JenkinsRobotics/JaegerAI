// Avatar library: every shipped pack as a gallery or a list. The Details panel beside it shows the chosen pack, where
// a look can be opened in a virtual player or worn as the avatar.
import { useState } from "react";
import type { Look } from "../../players.ts";
import {
  rememberCharacter,
  rememberedCharacter,
  usePackLibrary,
} from "../../usePackLibrary";
import { arrange, DEMO_LOOK, type Kind, type Sort } from "../../packs.ts";
import { Icon } from "../../../app-shell/AppShell";
import { BarMenu } from "./BarMenu.tsx";
import { PackDetails } from "./PackDetails.tsx";
import { PackGallery } from "./PackGallery.tsx";
import { PackList } from "./PackList.tsx";
import "./library.css";

const KINDS: [Kind, string][] = [
  ["all", "All"],
  ["3d", "3D"],
  ["2d", "2D"],
  ["led", "LED"],
];
const SORTS: [Sort["by"], string][] = [
  ["name", "Name"],
  ["version", "Version"],
  ["looks", "Looks"],
];
type View = "gallery" | "list";

export function Library({
  onOpened,
  onCharacter,
}: {
  onOpened: () => void;
  onCharacter: () => void;
}) {
  const {
    shelf,
    worn,
    note,
    changing,
    loading,
    activate: wear,
  } = usePackLibrary();
  const [find, setFind] = useState(""),
    [kind, setKind] = useState<Kind>("all"),
    [sort, setSort] = useState<Sort>({ by: "name", down: false });
  const [view, setView] = useState<View>(() =>
    localStorage.getItem("library-view") === "list" ? "list" : "gallery",
  );
  const [details, setDetails] = useState(
    () => localStorage.getItem("library-details") !== "0",
  );
  const [chosen, setChosen] = useState(rememberedCharacter);
  const shown = arrange(shelf, find, kind, sort),
    open = shelf.find((p) => p.pack === chosen);
  const openCharacter = (pack: string) => {
    rememberCharacter(pack);
    onCharacter();
  };
  const choose = (pack: string) => {
    setChosen(pack);
    rememberCharacter(pack);
    setDetails(true);
  };
  const show = (v: View) => {
    setView(v);
    localStorage.setItem("library-view", v);
  };
  const play = (l: Look) => {
    sessionStorage.setItem(DEMO_LOOK, `${l.pack}/${l.key}`);
    onOpened();
  };
  return (
    <div className="library">
      <div className="library-bar">
        <div className="chips" role="group" aria-label="Kind of look">
          {KINDS.map(([k, label]) => (
            <button
              key={k}
              aria-pressed={kind === k}
              onClick={() => setKind(k)}
            >
              {label}
            </button>
          ))}
        </div>
        <input
          type="search"
          placeholder="Filter by name or author"
          value={find}
          onChange={(e) => setFind(e.target.value)}
          aria-label="Filter packs"
        />
        <span className="library-tools">
          <span className="library-count">
            {shown.length} of {shelf.length} packs
          </span>
          <BarMenu
            label="Sort"
            icon="layers"
            text="Sort"
            value={sort.by}
            options={SORTS.map(([id, label]) => ({ id, label }))}
            onChoose={(by) => setSort({ by, down: false })}
          />
          <BarMenu
            label="View"
            icon={view === "list" ? "list" : "dashboard"}
            value={view}
            onChoose={show}
            options={[
              { id: "gallery", label: "Gallery view", icon: "dashboard" },
              { id: "list", label: "List view", icon: "list" },
            ]}
          />
          <button
            className="bar-button"
            aria-pressed={details}
            onClick={() => {
              setDetails(!details);
              localStorage.setItem("library-details", details ? "0" : "1");
            }}
          >
            <Icon name="sidebar-right" />
            <span>Details</span>
          </button>
        </span>
      </div>
      {note ? (
        <p className="note" role="status">
          {note}
        </p>
      ) : null}
      <div className="library-body">
        <div className="library-main">
          {view === "gallery" ? (
            <PackGallery
              packs={shown}
              chosen={chosen}
              worn={worn}
              changing={changing}
              onActivate={wear}
              onChoose={choose}
              onOpen={openCharacter}
            />
          ) : (
            <PackList
              packs={shown}
              chosen={chosen}
              worn={worn}
              sort={sort}
              onSort={setSort}
              onChoose={choose}
              onOpen={openCharacter}
            />
          )}
          {!shown.length ? (
            <p className="library-none">
              {loading ? "Loading avatar packs…" : "No pack matches."}
            </p>
          ) : null}
        </div>
        {details && open ? (
          <aside className="pack-details" aria-label="Details">
            <PackDetails
              pack={open}
              worn={worn}
              changing={changing}
              onPlay={play}
              onWear={wear}
              onOpen={() => openCharacter(open.pack)}
            />
          </aside>
        ) : null}
      </div>
    </div>
  );
}
