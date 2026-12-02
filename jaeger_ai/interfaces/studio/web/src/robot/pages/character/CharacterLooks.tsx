import { useState } from "react";
import type { Shelf } from "../../packs";
import type { Look } from "../../players";
import { useDemoPlayer } from "../demo/useDemoPlayer";
import { Animate } from "../demo/Animate";
import "../demo/demo.css";

function Preview({ look }: { look: string }) {
  const { player, note } = useDemoPlayer(look, 512);
  const [message, setMessage] = useState("");
  return (
    <div className="character-preview">
      <div>
        {player ? (
          <iframe title="Character preview" src={player.viewer} />
        ) : (
          <p>{note || "Preparing preview…"}</p>
        )}
        <p role="status">{message || note}</p>
      </div>
      {player && (
        <Animate key={player.id} player={player} onNote={setMessage} />
      )}
    </div>
  );
}

export function CharacterLooks({
  pack,
  selected,
  choose,
  worn,
  changing,
  activate,
}: {
  pack: Shelf;
  selected: string;
  choose: (s: string) => void;
  worn: string;
  changing: boolean;
  activate: (l: Look) => void;
}) {
  const [preview, setPreview] = useState(false);
  const look = pack.looks.find((l) => l.key === selected);
  return (
    <>
      <div className="character-actions">
        <label>
          Appearance{" "}
          <select
            aria-label="Appearance"
            value={selected}
            onChange={(e) => choose(e.target.value)}
          >
            {pack.looks.map((l) => (
              <option key={l.key} value={l.key}>
                {l.key.replaceAll("_", " ")} · {l.adapter || "unavailable"}
              </option>
            ))}
          </select>
        </label>
        <button
          disabled={!look?.body || changing}
          onClick={() => look && activate(look)}
        >
          {worn === `${pack.pack}/${selected}`
            ? "Reload active avatar"
            : "Activate avatar"}
        </button>
        <button disabled={!look?.body} onClick={() => setPreview(!preview)}>
          {preview ? "Close preview" : "Preview & interact"}
        </button>
      </div>
      <p className="character-hint">
        Preview has its own player. Activation applies this appearance with the
        selected character and preferred voice. Make default keeps the selection
        for future launches.
      </p>
      {!look?.body && (
        <p>{look?.reason || "This pack has no playable appearance."}</p>
      )}
      {preview && look?.body && (
        <Preview key={selected} look={`${pack.pack}/${selected}`} />
      )}
    </>
  );
}
