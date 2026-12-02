import {
  useState,
  useId,
  isValidElement,
  cloneElement,
  type ReactNode,
} from "react";
import { label, type Character } from "./character";

export function Field({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <div className="character-field">
      <label htmlFor={id}>{title}</label>
      {isValidElement<{ id?: string }>(children)
        ? cloneElement(children, { id })
        : children}
    </div>
  );
}

export function CharacterFields({
  sheet,
  change,
}: {
  sheet: Character;
  change: (s: Character) => void;
}) {
  const identity = sheet.identity ?? {},
    prompt = sheet.prompt ?? {};
  const text = (
    title: string,
    value: string | undefined,
    update: (s: string) => void,
    rows = 1,
  ) => (
    <Field title={title}>
      {rows > 1 ? (
        <textarea
          rows={rows}
          value={value ?? ""}
          onChange={(e) => update(e.target.value)}
        />
      ) : (
        <input value={value ?? ""} onChange={(e) => update(e.target.value)} />
      )}
    </Field>
  );
  return (
    <div className="character-fields">
      {text("Character name", sheet.name, (name) => change({ ...sheet, name }))}
      {text(
        "Description",
        sheet.description,
        (description) => change({ ...sheet, description }),
        2,
      )}
      {text("Role", identity.role, (role) =>
        change({ ...sheet, identity: { ...identity, role } }),
      )}
      <div className="character-pair">
        {text("Voice tone", identity.voice_tone, (voice_tone) =>
          change({ ...sheet, identity: { ...identity, voice_tone } }),
        )}
        {text("Preferred voice ID", identity.voice_id, (voice_id) =>
          change({ ...sheet, identity: { ...identity, voice_id } }),
        )}
      </div>
      {(["soul", "backstory", "custom_instructions"] as const).map((key) => (
        <div key={key}>
          {text(
            key === "soul" ? "Soul · core narrative" : label(key),
            prompt[key],
            (value) =>
              change({ ...sheet, prompt: { ...prompt, [key]: value } }),
            5,
          )}
        </div>
      ))}
      <Field title="Speech patterns · one per line">
        <textarea
          rows={3}
          value={(prompt.speech_patterns ?? []).join("\n")}
          onChange={(e) =>
            change({
              ...sheet,
              prompt: {
                ...prompt,
                speech_patterns: e.target.value.split("\n"),
              },
            })
          }
        />
      </Field>
      {Object.entries(sheet.lore ?? {}).map(([key, values]) => (
        <Field key={key} title={`${label(key)} · one per line`}>
          <textarea
            rows={3}
            value={values.join("\n")}
            onChange={(e) =>
              change({
                ...sheet,
                lore: { ...sheet.lore, [key]: e.target.value.split("\n") },
              })
            }
          />
        </Field>
      ))}
    </div>
  );
}

export function Traits({
  sheet,
  change,
}: {
  sheet: Character;
  change?: (s: Character) => void;
}) {
  const [groupName, setGroupName] = useState("expression");
  const presets: Record<string, string[]> = {
    hexaco: [
      "openness",
      "conscientiousness",
      "extraversion",
      "agreeableness",
      "neuroticism",
      "honesty_humility",
    ],
    special: [
      "strength",
      "perception",
      "endurance",
      "charisma",
      "intelligence",
      "agility",
      "luck",
    ],
    expression: [
      "sarcasm",
      "warmth",
      "verbosity",
      "formality",
      "directness",
      "humor",
      "empathy",
      "aggression",
    ],
    domains: [
      "science",
      "philosophy",
      "combat",
      "art",
      "politics",
      "technology",
      "nature",
      "psychology",
    ],
  };
  const groups = Object.entries(sheet.traits ?? {});
  return (
    <div className="character-traits">
      {!groups.length ? (
        <p>This profile has no trait values. Add a trait group below.</p>
      ) : (
        groups.map(([group, values]) => (
          <section key={group}>
            <h3>
              {group === "hexaco" || group === "special"
                ? group.toUpperCase()
                : label(group)}
            </h3>
            {Object.entries(values).map(([key, value]) => (
              <label className="character-trait" key={key}>
                <span>{label(key)}</span>
                {change ? (
                  <input
                    type="range"
                    min="0"
                    max="1"
                    step="0.01"
                    value={value}
                    onChange={(e) =>
                      change({
                        ...sheet,
                        traits: {
                          ...sheet.traits,
                          [group]: { ...values, [key]: +e.target.value },
                        },
                      })
                    }
                  />
                ) : (
                  <meter min={0} max={1} value={value} />
                )}
                <output>{Math.round(value * 100)}</output>
              </label>
            ))}
          </section>
        ))
      )}
      {change && (
        <section>
          <h3>Add a trait group</h3>
          <p>New values start at a neutral 50 out of 100.</p>
          <div className="character-actions">
            <select
              aria-label="Trait group"
              value={groupName}
              onChange={(e) => setGroupName(e.target.value)}
            >
              {Object.keys(presets).map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
            <button
              disabled={!!sheet.traits?.[groupName]}
              onClick={() =>
                change({
                  ...sheet,
                  traits: {
                    ...sheet.traits,
                    [groupName]: Object.fromEntries(
                      presets[groupName].map((k) => [k, 0.5]),
                    ),
                  },
                })
              }
            >
              Add group
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
