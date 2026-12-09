import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { useCharacterDocument } from "./useCharacterDocument";
import { cardUrl, fileUrl, type Shelf } from "../../packs";
import type { ActivateAvatar } from "../../usePackLibrary";
import { PackFiles } from "../demo/PackFiles";
import { CharacterFields, Traits } from "./CharacterFields";
import { CharacterLooks } from "./CharacterLooks";
import { PackParameters } from "./PackParameters";
import "./character.css";

const TABS = [
  "Overview",
  "Character",
  "Traits",
  "Looks & controls",
  "Assets",
  "Pack settings",
] as const;

export function CharacterWorkspace({
  pack,
  worn,
  selectedProfile,
  defaultAvatar,
  defaultProfile,
  changing,
  activationNote,
  activate,
  selector,
  refresh,
}: {
  pack: Shelf;
  worn: string;
  selectedProfile: string;
  defaultAvatar: string;
  defaultProfile: string;
  changing: boolean;
  activationNote: string;
  activate: ActivateAvatar;
  selector: ReactNode;
  refresh: () => void;
}) {
  const {
    loaded,
    draft,
    setDraft,
    profile,
    setProfile,
    look,
    setLook,
    message,
    error,
    busy,
    editingLocked,
    dirty,
    reload,
    save,
    validate,
  } = useCharacterDocument(pack.pack, refresh);
  const tabsId = useId();
  const [tab, setTab] = useState<(typeof TABS)[number]>("Overview");
  const sheet = draft?.profiles[profile]?.character;
  const selectedLook = pack.looks.find((l) => l.key === look);
  const canActivate =
    !dirty && !busy && !changing && !!(sheet || selectedLook?.body);
  const selectAvatar = (make_default = false) =>
    activate(
      { pack: pack.pack, key: look },
      { profile, revision: loaded?.revision, make_default },
    );
  function moveTab(event: KeyboardEvent<HTMLElement>) {
    const current = TABS.indexOf(tab);
    const count = TABS.length;
    const positions: Record<string, number | undefined> = {
      ArrowLeft: (current + count - 1) % count, ArrowRight: (current + 1) % count, Home: 0, End: count - 1,
    };
    const next = positions[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setTab(TABS[next]);
    event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }
  return (
    <div className="character-workspace">
      <header>
        <fieldset className="character-fieldset" disabled={busy || changing}>{selector}</fieldset>
        <span />
        {dirty && <small>Unsaved changes</small>}
        <button
          disabled={busy || (!draft && !error)}
          onClick={() => {
            if (
              !dirty ||
              window.confirm("Discard changes and reload this pack?")
            )
              void reload();
          }}
        >
          Reload
        </button>
        <button className="primary" disabled={!dirty || busy} onClick={save}>
          {busy ? "Working…" : "Save changes"}
        </button>
      </header>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {activationNote && <p role="status">{activationNote}</p>}
      {!draft ? (
        <p>{error ? "The pack could not be opened." : "Loading character…"}</p>
      ) : (
        <>
          <div className="character-heading">
            {(pack.card || draft.profiles[profile]?.card) && (
              <img
                src={
                  draft.profiles[profile]?.card
                    ? fileUrl(pack.pack, draft.profiles[profile].card!)
                    : cardUrl(pack)
                }
                alt=""
              />
            )}
            <div>
              <h1>{draft.name}</h1>
              <p>
                {draft.description || sheet?.identity?.role || "Avatar pack"}
              </p>
              <small>
                {draft.version} · {Object.keys(draft.profiles).length} profiles
                · {pack.looks.length} appearances
                {worn.split("/")[0] === pack.pack ? " · Active avatar" : ""}
              </small>
            </div>
            <button disabled={!canActivate} onClick={() => void selectAvatar()}>
              {worn === `${pack.pack}/${look}` && selectedProfile === profile
                ? "Reload active avatar"
                : "Activate avatar"}
            </button>
            <button
              disabled={!canActivate}
              onClick={() => void selectAvatar(true)}
            >
              {defaultAvatar === `${pack.pack}/${look}` &&
              defaultProfile === profile
                ? "★ Startup default"
                : "Make default"}
            </button>
          </div>
          {dirty && <p>Save changes before activating this avatar.</p>}
          <nav
            className="character-tabs"
            aria-label="Character panels"
            role="tablist"
            onKeyDown={moveTab}
          >
            {TABS.map((t, index) => (
              <button
                key={t}
                id={`${tabsId}-${index}`}
                type="button"
                role="tab"
                aria-selected={t === tab}
                aria-controls={`${tabsId}-panel`}
                tabIndex={t === tab ? 0 : -1}
                onClick={() => setTab(t)}
              >
                {t}
              </button>
            ))}
          </nav>
          <div className="character-content" role="tabpanel" id={`${tabsId}-panel`} aria-labelledby={`${tabsId}-${TABS.indexOf(tab)}`}>
            <fieldset className="character-fieldset" disabled={editingLocked}>
              {["Overview", "Character", "Traits"].includes(tab) && (
                <label className="character-profile">
                  Character profile{" "}
                  <select
                    aria-label="Character profile"
                    value={profile}
                    onChange={(e) => setProfile(e.target.value)}
                    disabled={!Object.keys(draft.profiles).length}
                  >
                    {Object.keys(draft.profiles).map((p) => (
                      <option key={p}>{p}</option>
                    ))}
                  </select>
                </label>
              )}
              {tab === "Overview" && (
                <>
                  <p>
                    {sheet?.description ||
                      sheet?.identity?.role ||
                      "This pack supplies visual appearances without a character profile."}
                  </p>
                  <dl className="character-facts">
                    <dt>Preferred voice</dt>
                    <dd>{sheet?.identity?.voice_id || "Not specified"}</dd>
                    <dt>Voice tone</dt>
                    <dd>{sheet?.identity?.voice_tone || "Not specified"}</dd>
                    <dt>Author</dt>
                    <dd>{sheet?.author || pack.author || "Not specified"}</dd>
                    <dt>License</dt>
                    <dd>{sheet?.license || pack.license || "Not specified"}</dd>
                    <dt>Default appearance</dt>
                    <dd>{draft.default_representation || "None"}</dd>
                  </dl>
                  {sheet && <Traits sheet={sheet} />}
                  <p className="character-hint">
                    Traits describe this character; they are not measured
                    abilities or hardware capabilities.
                  </p>
                </>
              )}
              {tab === "Character" &&
                (sheet ? (
                  <>
                    <CharacterFields
                      sheet={sheet}
                      change={(character) =>
                        setDraft({
                          ...draft,
                          profiles: {
                            ...draft.profiles,
                            [profile]: { ...draft.profiles[profile], character },
                          },
                        })
                      }
                    />
                    <p className="character-hint">
                      Activate avatar applies this saved character, traits,
                      preferred voice and appearance together. Your agent’s memory
                      and permissions stay with its instance.
                    </p>
                  </>
                ) : (
                  <p>
                    This pack has no character profile. Add one in Pack settings.
                  </p>
                ))}
              {tab === "Traits" &&
                (sheet ? (
                  <Traits
                    sheet={sheet}
                    change={(character) =>
                      setDraft({
                        ...draft,
                        profiles: {
                          ...draft.profiles,
                          [profile]: { ...draft.profiles[profile], character },
                        },
                      })
                    }
                  />
                ) : (
                  <p>No character profile.</p>
                ))}
              {tab === "Looks & controls" && (
                <CharacterLooks
                  pack={pack}
                  selected={look}
                  choose={setLook}
                  worn={worn}
                  changing={changing || dirty || busy}
                  activate={(appearance) =>
                    activate(appearance, { profile, revision: loaded?.revision })
                  }
                />
              )}
              {tab === "Assets" && <PackFiles pack={pack.pack} />}
              {tab === "Pack settings" && (
                <PackParameters
                  data={draft}
                  change={setDraft}
                  validate={validate}
                />
              )}
            </fieldset>
          </div>
        </>
      )}
    </div>
  );
}
