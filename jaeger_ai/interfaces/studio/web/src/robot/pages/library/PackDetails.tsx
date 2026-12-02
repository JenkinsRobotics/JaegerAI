// One pack in full: what it says about itself, and each look to play or wear.
import type { Look } from "../../players.ts";
import { cardUrl, type Shelf } from "../../packs.ts";

export function PackDetails({
  pack,
  worn,
  changing,
  onPlay,
  onWear,
  onOpen,
}: {
  pack: Shelf;
  worn: string;
  changing: boolean;
  onPlay: (l: Look) => void;
  onWear: (l: Look) => void;
  onOpen: () => void;
}) {
  return (
    <>
      {pack.card ? <img src={cardUrl(pack)} alt="" /> : null}
      <h3>{pack.name}</h3>
      <button className="primary" onClick={onOpen}>
        Open character
      </button>
      {pack.description ? <p>{pack.description}</p> : null}
      <dl>
        <dt>Version</dt>
        <dd>{pack.version || "—"}</dd>
        <dt>Pack</dt>
        <dd>{pack.pack}</dd>
        <dt>Author</dt>
        <dd>{pack.author || "—"}</dd>
        <dt>License</dt>
        <dd>{pack.license || "—"}</dd>
      </dl>
      <h4>Looks</h4>
      <ul>
        {pack.looks.map((l) => {
          const name = `${l.pack}/${l.key}`;
          return (
            <li key={l.key}>
              <span>
                <b>{l.key ? l.key.replaceAll("_", " ") : "unreadable"}</b>
                <small>{l.adapter || l.reason}</small>
              </span>
              {l.body ? (
                <span className="do">
                  <button className="ghost" onClick={() => onPlay(l)}>
                    Play
                  </button>
                  <button
                    className="ghost"
                    disabled={changing || worn === name}
                    onClick={() => onWear(l)}
                  >
                    {worn === name ? "Active" : "Activate"}
                  </button>
                </span>
              ) : (
                <small title={l.reason}>not a body</small>
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
}
