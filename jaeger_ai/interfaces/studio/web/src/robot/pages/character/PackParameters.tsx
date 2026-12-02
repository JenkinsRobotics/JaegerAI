import { useState } from "react";
import { Field } from "./CharacterFields";
import type { Document } from "./character";

function JsonField({
  title,
  value,
  update,
}: {
  title: string;
  value: unknown;
  update: (value: unknown) => Promise<void>;
}) {
  const [text, setText] = useState(() => JSON.stringify(value, null, 2)),
    [error, setError] = useState("");
  return (
    <section>
      <Field title={title}>
        <textarea
          className="character-json"
          rows={12}
          spellCheck={false}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setError("");
          }}
        />
      </Field>
      <button
        onClick={async () => {
          try {
            const parsed: unknown = JSON.parse(text);
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
              throw new Error("Use a JSON object.");
            await update(parsed);
            setError("Applied to draft. Save changes to write the pack.");
          } catch (e) {
            setError(String(e));
          }
        }}
      >
        Apply to draft
      </button>
      <p role="status">{error}</p>
    </section>
  );
}

export function PackParameters({
  data,
  change,
  validate,
}: {
  data: Document;
  change: (d: Document) => void;
  validate: (d: Document) => Promise<Document>;
}) {
  const [profileId, setProfileId] = useState(""),
    [problem, setProblem] = useState("");
  const addProfile = () => {
    if (!/^[a-z][a-z0-9_]*$/.test(profileId) || profileId in data.profiles) {
      setProblem(
        "Use a unique lowercase profile ID with letters, numbers or underscores.",
      );
      return;
    }
    change({
      ...data,
      default_profile: data.default_profile || profileId,
      profiles: {
        ...data.profiles,
        [profileId]: {
          character: {
            name: data.name,
            identity: {},
            prompt: {},
            traits: {},
            lore: {},
          },
        },
      },
    });
    setProfileId("");
    setProblem("Profile added to the draft. Save changes to keep it.");
  };
  return (
    <div className="character-fields">
      <Field title="Pack name">
        <input
          value={data.name}
          onChange={(e) => change({ ...data, name: e.target.value })}
        />
      </Field>
      <Field title="Version">
        <input
          value={data.version}
          onChange={(e) => change({ ...data, version: e.target.value })}
        />
      </Field>
      <Field title="Pack description">
        <textarea
          rows={3}
          value={data.description ?? ""}
          onChange={(e) => change({ ...data, description: e.target.value })}
        />
      </Field>
      <Field title="Default character profile">
        <select
          value={data.default_profile ?? ""}
          disabled={!Object.keys(data.profiles).length}
          onChange={(e) => change({ ...data, default_profile: e.target.value })}
        >
          {Object.keys(data.profiles).map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </Field>
      <Field title="Default appearance">
        <select
          value={data.default_representation ?? ""}
          disabled={!Object.keys(data.representations).length}
          onChange={(e) =>
            change({ ...data, default_representation: e.target.value })
          }
        >
          {Object.keys(data.representations).map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </Field>
      <section>
        <Field title="New profile ID">
          <input
            value={profileId}
            onChange={(e) => setProfileId(e.target.value)}
            placeholder="my_character"
          />
        </Field>
        <button disabled={!profileId} onClick={addProfile}>
          Add character profile
        </button>
        <p role="status">{problem}</p>
      </section>
      <details>
        <summary>Character profiles · advanced</summary>
        <p>
          Edit traits, lore, portrait paths and additional character fields.
          Values are validated on save.
        </p>
        <JsonField
          title="Profiles JSON"
          value={data.profiles}
          update={async (v) =>
            change(
              await validate({ ...data, profiles: v as Document["profiles"] }),
            )
          }
        />
      </details>
      <details>
        <summary>Appearance parameters · advanced</summary>
        <p>
          Pack-local asset references, expression mappings, render and
          performance defaults. Reload an active appearance after saving.
        </p>
        <JsonField
          title="Appearances JSON"
          value={data.representations}
          update={async (v) =>
            change(
              await validate({
                ...data,
                representations: v as Document["representations"],
              }),
            )
          }
        />
      </details>
      <details>
        <summary>Source provenance</summary>
        <pre>{JSON.stringify(data.sources, null, 2)}</pre>
      </details>
    </div>
  );
}
