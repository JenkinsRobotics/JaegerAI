import type { Model } from "./types";

export type ModelResidency = "local" | "cloud";

export type ProviderModelGroup = {
  providerKey: string;
  providerLabel: string;
  residency: ModelResidency;
  models: Model[];
};

export type ResidencySection = {
  residency: ModelResidency;
  title: string;
  groups: ProviderModelGroup[];
  count: number;
};

const NON_CHAT_PATTERNS = [
  "-tts",
  "_tts",
  "customvoice",
  "kokoro",
  "piper",
  "whisper",
  "parakeet",
  "sensevoice",
  "embed",
  "bge-",
  "rerank",
];

const LOCAL_PROVIDERS = new Set([
  "ollama",
  "ollama_local",
  "omlx_local",
  "omlx",
  "local_gguf",
  "local_mlx",
  "llama_cpp",
  "mlx",
  "local",
]);

const PROVIDER_META: Record<string, { label: string; residency: ModelResidency; order: number }> = {
  ollama_local: { label: "Ollama (Local)", residency: "local", order: 10 },
  ollama: { label: "Ollama (Local)", residency: "local", order: 10 },
  omlx_local: { label: "oMLX (Local)", residency: "local", order: 20 },
  omlx: { label: "oMLX (Local)", residency: "local", order: 20 },
  local_gguf: { label: "On-Device GGUF", residency: "local", order: 30 },
  local_mlx: { label: "On-Device MLX", residency: "local", order: 40 },
  llama_cpp: { label: "On-Device GGUF", residency: "local", order: 30 },
  mlx: { label: "On-Device MLX", residency: "local", order: 40 },
  local: { label: "Local Models", residency: "local", order: 50 },
  ollama_cloud: { label: "Ollama Cloud", residency: "cloud", order: 10 },
  gemini: { label: "Google Gemini", residency: "cloud", order: 20 },
  anthropic: { label: "Anthropic", residency: "cloud", order: 30 },
  openai: { label: "OpenAI", residency: "cloud", order: 40 },
  openrouter: { label: "OpenRouter", residency: "cloud", order: 50 },
  xai: { label: "xAI", residency: "cloud", order: 60 },
  deepseek: { label: "DeepSeek", residency: "cloud", order: 70 },
  provider: { label: "Provider Models", residency: "cloud", order: 80 },
};

export function isChatCapableModel(model: Pick<Model, "id" | "chat_capable">): boolean {
  if (model.chat_capable === false) return false;
  const low = (model.id || "").trim().toLowerCase();
  if (!low) return false;
  return !NON_CHAT_PATTERNS.some((tok) => low.includes(tok));
}

export function classifyModelProvider(model: Model): {
  providerKey: string;
  providerLabel: string;
  residency: ModelResidency;
  order: number;
} {
  const idLow = (model.id || "").trim().toLowerCase();
  const rawProv = (model.provider || model.source || "").trim().toLowerCase();
  const explicitCloud = model.residency === "cloud" || model.is_cloud === true;
  const explicitLocal = model.residency === "local" || model.is_cloud === false;

  let key = "";
  // 1. Explicit provider namespace prefix on model ID always wins.
  if (idLow.startsWith("omlx:")) key = "omlx_local";
  else if (idLow.startsWith("gguf:")) key = "local_gguf";
  else if (idLow.startsWith("mlx:")) key = "local_mlx";
  else if (idLow.endsWith(":cloud") || idLow.endsWith("-cloud") || idLow.startsWith("ollama_cloud:")) key = "ollama_cloud";
  else if (idLow.startsWith("gemini:") || idLow.startsWith("google:")) key = "gemini";
  else if (idLow.startsWith("anthropic:")) key = "anthropic";
  else if (idLow.startsWith("openai:")) key = "openai";
  else if (idLow.startsWith("openrouter:")) key = "openrouter";
  else if (idLow.startsWith("xai:")) key = "xai";
  else if (idLow.startsWith("deepseek:")) key = "deepseek";
  else if (idLow.startsWith("ollama:")) key = explicitCloud ? "ollama_cloud" : "ollama_local";
  // 2. Trust authoritative provider metadata from Gateway/host before guessing from model names
  //    (prevents local Ollama models like `gpt-oss:20b` or `deepseek-r1:8b` from landing under OpenAI/DeepSeek).
  else if (rawProv && rawProv !== "gateway" && rawProv !== "active" && rawProv !== "provider") key = rawProv;
  // 3. Heuristic fallback when provider metadata is missing or generic ("gateway" / "provider").
  else if (idLow.startsWith("gemini-")) key = "gemini";
  else if (idLow.startsWith("claude-")) key = "anthropic";
  else if (!explicitLocal && /^(gpt-|o1|o3|o4)/.test(idLow)) key = "openai";
  else if (idLow.startsWith("grok-")) key = "xai";
  else if (model.path) key = "local";
  else if (rawProv === "provider" || explicitCloud) key = "provider";
  else key = "ollama_local";

  if (key === "ollama") key = explicitCloud ? "ollama_cloud" : "ollama_local";

  const known = PROVIDER_META[key];
  if (known) {
    return {
      providerKey: key,
      providerLabel: model.provider_label || known.label,
      residency: model.residency || (typeof model.is_cloud === "boolean" ? (model.is_cloud ? "cloud" : "local") : known.residency),
      order: known.order,
    };
  }

  const residency: ModelResidency =
    model.residency ||
    (typeof model.is_cloud === "boolean"
      ? model.is_cloud
        ? "cloud"
        : "local"
      : LOCAL_PROVIDERS.has(key) || Boolean(model.path)
        ? "local"
        : "cloud");

  const fallbackLabel =
    model.provider_label ||
    (key ? key.replace(/[_-]+/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()) : residency === "local" ? "Local Models" : "Cloud Providers");

  return { providerKey: key || residency, providerLabel: fallbackLabel, residency, order: 90 };
}

export function isLocalProviderOrModel(provider: string | undefined, modelId: string | undefined): boolean {
  const prov = (provider || "").trim().toLowerCase();
  if (prov) {
    if (prov === "ollama_cloud") return false;
    if (LOCAL_PROVIDERS.has(prov)) return true;
    if (["gemini", "anthropic", "openai", "openrouter", "xai", "deepseek"].includes(prov)) return false;
  }
  const id = (modelId || "").trim();
  if (!id) return false;
  return classifyModelProvider({ id, source: prov || "" }).residency === "local";
}

export function groupChatModels(
  models: Model[],
  query = "",
  scope: "all" | ModelResidency = "all",
  activeModelId = "",
): ResidencySection[] {
  const q = query.trim().toLowerCase();
  const bySection: Record<ModelResidency, Map<string, { label: string; order: number; items: Model[] }>> = {
    local: new Map(),
    cloud: new Map(),
  };

  const seen = new Set<string>();
  for (const model of models) {
    const id = (model.id || "").trim();
    if (!id || seen.has(id)) continue;
    // Always keep the currently active model visible even if unusual, otherwise hide non-chat TTS/embedding models.
    if (id !== activeModelId && !isChatCapableModel(model)) continue;
    seen.add(id);

    const meta = classifyModelProvider(model);
    if (scope !== "all" && meta.residency !== scope) continue;
    if (q) {
      const haystack = `${id} ${model.label || ""} ${meta.providerLabel} ${meta.providerKey} ${meta.residency}`.toLowerCase();
      if (!haystack.includes(q)) continue;
    }

    const bucketMap = bySection[meta.residency];
    let bucket = bucketMap.get(meta.providerKey);
    if (!bucket) {
      bucket = { label: meta.providerLabel, order: meta.order, items: [] };
      bucketMap.set(meta.providerKey, bucket);
    }
    bucket.items.push(model);
  }

  const sections: ResidencySection[] = [];
  for (const [residency, title] of [
    ["local", "Local"],
    ["cloud", "Cloud"],
  ] as const) {
    const groups: ProviderModelGroup[] = [...bySection[residency].entries()]
      .sort((a, b) => a[1].order - b[1].order || a[1].label.localeCompare(b[1].label))
      .map(([providerKey, info]) => ({
        providerKey,
        providerLabel: info.label,
        residency,
        models: info.items,
      }));
    const count = groups.reduce((acc, g) => acc + g.models.length, 0);
    if (count > 0) {
      sections.push({ residency, title, groups, count });
    }
  }
  return sections;
}
