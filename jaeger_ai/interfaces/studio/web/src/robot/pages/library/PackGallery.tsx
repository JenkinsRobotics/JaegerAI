/** Portrait cards keep identity, authored traits and actions together. */
import { Icon } from "../../../app-shell/AppShell";
import { cardUrl, defaultLook, kindOf, type Shelf } from "../../packs";
import type { ActivateAvatar } from "../../usePackLibrary";
import "./cards.css";

const SHORT_TRAITS: Record<string, string> = {
  openness: "Open",
  conscientiousness: "Cons",
  extraversion: "Extr",
  agreeableness: "Agree",
  neuroticism: "Neur",
  honesty_humility: "H–H",
  directness: "Direct",
  formality: "Formal",
  verbosity: "Verb",
  intelligence: "Int",
  perception: "Perc",
  endurance: "End",
};

export function PackGallery({
  packs,
  chosen,
  worn,
  changing,
  onChoose,
  onOpen,
  onActivate,
}: {
  packs: Shelf[];
  chosen: string;
  worn: string;
  changing: boolean;
  onChoose: (pack: string) => void;
  onOpen: (pack: string) => void;
  onActivate: ActivateAvatar;
}) {
  return (
    <div className="pack-gallery">
      {packs.map((p) => {
        const active = worn.split("/")[0] === p.pack,
          look = defaultLook(p);
        const description =
          p.role || p.description || `${p.looks.length} available appearances`;
        return (
          <article
            key={p.pack}
            className="pack-card"
            data-selected={chosen === p.pack}
            data-active={active}
            aria-label={p.name}
          >
            <button
              className="pack-card-select"
              aria-label={`Show details for ${p.name}`}
              aria-pressed={chosen === p.pack}
              onClick={() => onChoose(p.pack)}
            >
              <span className="pack-art">
                {p.card ? (
                  <img src={cardUrl(p)} alt="" loading="lazy" />
                ) : (
                  <span className="pack-art-fallback">
                    <Icon name="character" />
                    <b>{p.name.slice(0, 1)}</b>
                  </span>
                )}
              </span>
              <span className="pack-card-badges">
                {p.version && <span>v{p.version}</span>}
                <span className={active ? "pack-active-badge" : ""}>
                  {active
                    ? "✓ Active"
                    : `${p.looks.length} ${p.looks.length === 1 ? "look" : "looks"}`}
                </span>
              </span>
              <span className="pack-card-identity">
                <b title={p.name}>{p.name}</b>
                <span title={description}>{description}</span>
              </span>
            </button>
            <div className="pack-card-footer">
              {p.looks.some(look => look.key) && <div className="pack-card-looks" role="group" aria-label={`${p.name} appearances`}>
                {p.looks.filter(look => look.key).map((candidate) => {
                  const name = `${candidate.pack}/${candidate.key}`;
                  const activeLook = worn === name;
                  return <button
                    type="button"
                    key={candidate.key}
                    aria-pressed={activeLook}
                    disabled={changing || !candidate.body}
                    title={candidate.reason || `Use ${candidate.key.replaceAll("_", " ")}`}
                    onClick={() => void onActivate(candidate)}
                  >{kindOf(candidate).toUpperCase()} · {candidate.key.replaceAll("_", " ")}</button>;
                })}
              </div>}
              <dl className="pack-card-traits" aria-label="Character traits">
                {(p.traits ?? []).map((t) => (
                  <div
                    key={t.name}
                    title={`${t.name.replaceAll("_", " ")} · character preference out of 100`}
                  >
                    <dt title={t.name.replaceAll("_", " ")}>
                      {SHORT_TRAITS[t.name] ?? t.name.replaceAll("_", " ")}
                    </dt>
                    <dd>{t.value}</dd>
                  </div>
                ))}
              </dl>
              <div className="pack-card-actions">
                <button
                  className="pack-card-activate"
                  disabled={
                    changing || active || (!look?.body && !p.default_profile)
                  }
                  title={
                    active
                      ? "This avatar is selected"
                      : look?.body
                        ? "Use this character, preferred voice and appearance"
                        : "Open character to inspect available appearances"
                  }
                  onClick={() =>
                    void onActivate(look || { pack: p.pack, key: "" })
                  }
                >
                  {active ? "✓ Active" : "Activate"}
                </button>
                <button
                  className="pack-card-open"
                  onClick={() => onOpen(p.pack)}
                >
                  Open character
                </button>
              </div>
            </div>
          </article>
        );
      })}
    </div>
  );
}
