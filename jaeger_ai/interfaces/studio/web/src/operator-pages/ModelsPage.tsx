/** models page: owns its catalog queries and form state. */
import { useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';
import { ModelLibrary } from '../models/ModelLibrary';
import type { Model } from '../types';
import { HINTS, TITLES } from './catalog';
import { Card, Field, Toggle } from './controls';
import { usePageControls, usePageQuery, type PageProps } from './usePageControls';
export function ModelsPage(props: PageProps) {
  const { settings, act, setError } = props;
  const { agent, saveButton } = usePageControls(props);
  const [models, setModels] = useState<Model[]>([]);
  const [secret, setSecret] = useState("");
  usePageQuery('/api/models', setModels, setError, 30000);

  const a = settings.agent;
  return (
    <SettingsPage title={TITLES.models} hint={HINTS.models}>
      <div className="page-actions">
        {saveButton}
        <button
          onClick={() =>
            act(async () => {
              setModels(await api<Model[]>("/api/models/discover", {}));
            }, "Provider models refreshed.")
          }
        >
          Discover provider models
        </button>
      </div>
      <div className="cards-grid">
        <Card title="Primary model">
          <div className="form-grid">
            <Field label="Provider">
              <select
                value={a.provider}
                onChange={(e) => agent({ provider: e.target.value })}
              >
                {[
                  "llama_cpp",
                  "mlx",
                  "openai",
                  "ollama",
                  "lmstudio",
                  "anthropic",
                  "gemini",
                ].map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </Field>
            <Field label="Model ID">
              <input
                value={a.model}
                onChange={(e) => agent({ model: e.target.value })}
              />
            </Field>
            <Field
              label="Local model path"
              hint="GGUF for llama.cpp; model directory for MLX."
            >
              <input
                value={a.model_path}
                onChange={(e) => agent({ model_path: e.target.value })}
              />
            </Field>
            <Field label="Provider endpoint">
              <input
                placeholder="http://127.0.0.1:11434/v1"
                value={a.base_url}
                onChange={(e) => agent({ base_url: e.target.value })}
              />
            </Field>
            <Field label="API key environment variable">
              <input
                placeholder="OPENAI_API_KEY"
                value={a.api_key_env}
                onChange={(e) => agent({ api_key_env: e.target.value })}
              />
            </Field>
            <Field
              label="Store API key"
              hint="Stored locally; never returned by the settings API."
            >
              <div className="inline">
                <input
                  type="password"
                  autoComplete="new-password"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
                <button
                  disabled={!a.api_key_env || !secret}
                  onClick={() =>
                    act(async () => {
                      await api("/api/credentials", {
                        name: a.api_key_env,
                        value: secret,
                      });
                      setSecret("");
                    }, "Credential saved.")
                  }
                >
                  Store
                </button>
              </div>
            </Field>
          </div>
        </Card>
        <Card title="Turn limits">
          <div className="form-grid">
            {(
              [
                "ctx",
                "max_tokens",
                "max_iterations",
                "max_tool_calls",
                "turn_timeout_s",
                "turn_token_budget",
              ] as const
            ).map((k) => (
              <Field
                key={k}
                label={
                  {
                    ctx: "Context tokens",
                    max_tokens: "Reply tokens",
                    max_iterations: "Model rounds",
                    max_tool_calls: "Tool calls",
                    turn_timeout_s: "Turn timeout (seconds)",
                    turn_token_budget: "Total token cap (0 = off)",
                  }[k]
                }
              >
                <input
                  type="number"
                  min={k === "turn_token_budget" ? 0 : 1}
                  value={a[k]}
                  onChange={(e) => agent({ [k]: Number(e.target.value) })}
                />
              </Field>
            ))}
          </div>
          <Toggle
            label="Protect the model’s context window"
            checked={a.context_protection}
            onChange={(b) => agent({ context_protection: b })}
          />
        </Card>
      </div>
      <ModelLibrary act={act} setError={setError} />
      <Card title="Available models">
        {models.length ? (
          models.map((m) => (
            <div className="list-row" key={m.path || m.source + m.id}>
              <div>
                <strong>{m.id}</strong>
                <small>{m.path || m.source}</small>
              </div>
              <button
                onClick={() =>
                  agent(
                    m.path
                      ? {
                        provider: "llama_cpp",
                        model: m.id,
                        model_path: m.path,
                      }
                      : { model: m.id },
                  )
                }
              >
                Select
              </button>
            </div>
          ))
        ) : (
          <p className="dim">
            Enter a model ID or local path, or save a provider endpoint and
            discover its models.
          </p>
        )}
      </Card>
    </SettingsPage>
  );

}
