"""Optional Model Provider Registry covering Hermes (~36) & OpenClaw (~60) providers.

Every adapter in this module is strictly OPTIONAL and FAIL-CLOSED:
- When a provider's environment credential or Jaeger OAuth grant is absent,
  `is_configured` is `False` and the provider remains completely unwired.
- Never reads archived keys or copies secrets from Hermes or other applications.
- Reuses Jaeger's native `OpenAICompatModel` / `AnthropicModel` / OAuth transports.

Provider catalog parity compared against Hermes Agent (MIT, Nous Research) and
OpenClaw (MIT, OpenClaw Foundation).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .google_ai_ultra import build_google_ultra_model, google_ultra_auth_status
from .nous_portal import build_nous_portal_model, nous_auth_status
from .providers import OpenAICompatModel


@dataclass(frozen=True, slots=True)
class OptionalProviderSpec:
    id: str
    name: str
    kind: str  # "subscription" | "cloud" | "local" | "gateway"
    api_key_env: str = ""
    base_url_env: str = ""
    default_base_url: str = ""
    auth_type: str = "api_key"  # "api_key" | "oauth_device_code" | "oauth_pkce" | "local_optional_key"
    aliases: tuple[str, ...] = ()
    docs_url: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


OPTIONAL_PROVIDER_SPECS: tuple[OptionalProviderSpec, ...] = (
    # Subscription / Portal OAuth providers
    OptionalProviderSpec("nous", "Nous Research Portal", "subscription", "NOUS_API_KEY", "NOUS_BASE_URL", "https://inference-api.nousresearch.com/v1", "oauth_device_code", ("nous-portal", "nousresearch"), "https://portal.nousresearch.com", "Nous Research Portal OAuth device-code or API key inference."),
    OptionalProviderSpec("google-ai-ultra", "Google AI Ultra (OAuth)", "subscription", "", "GOOGLE_AI_ULTRA_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai", "oauth_pkce", ("google_ai_ultra", "google-account"), "https://ai.dev/ultra", "Direct Google AI Ultra PKCE OAuth subscription path (requires registered client ID)."),
    OptionalProviderSpec("qwen-oauth", "Qwen Portal (OAuth)", "subscription", "QWEN_API_KEY", "QWEN_BASE_URL", "https://portal.qwen.ai/v1", "oauth_device_code", ("qwen-portal",), "https://qwen.ai", "Qwen Portal OAuth or DashScope-compatible inference."),
    # Major Cloud Inference Providers (Hermes + OpenClaw parity)
    OptionalProviderSpec("xai", "xAI (Grok API)", "cloud", "XAI_API_KEY", "XAI_BASE_URL", "https://api.x.ai/v1", "api_key", ("grok-api",), "https://console.x.ai", "xAI Grok API (separate from Grok CLI/xAI OAuth subscription)."),
    OptionalProviderSpec("deepseek", "DeepSeek", "cloud", "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1", "api_key", (), "https://platform.deepseek.com", "DeepSeek Chat and R1 reasoning models."),
    OptionalProviderSpec("fireworks", "Fireworks AI", "cloud", "FIREWORKS_API_KEY", "FIREWORKS_BASE_URL", "https://api.fireworks.ai/inference/v1", "api_key", ("fireworks-ai",), "https://fireworks.ai", "Fast serverless open-weights inference."),
    OptionalProviderSpec("together", "Together AI", "cloud", "TOGETHER_API_KEY", "TOGETHER_BASE_URL", "https://api.together.xyz/v1", "api_key", ("together-ai",), "https://api.together.xyz", "Together open-weights model cloud."),
    OptionalProviderSpec("groq", "Groq", "cloud", "GROQ_API_KEY", "GROQ_BASE_URL", "https://api.groq.com/openai/v1", "api_key", (), "https://console.groq.com", "Low-latency LPU inference."),
    OptionalProviderSpec("cerebras", "Cerebras", "cloud", "CEREBRAS_API_KEY", "CEREBRAS_BASE_URL", "https://api.cerebras.ai/v1", "api_key", (), "https://cloud.cerebras.ai", "Wafer-scale high-speed inference."),
    OptionalProviderSpec("deepinfra", "DeepInfra", "cloud", "DEEPINFRA_API_KEY", "DEEPINFRA_BASE_URL", "https://api.deepinfra.com/v1/openai", "api_key", (), "https://deepinfra.com", "Serverless open-weights endpoints."),
    OptionalProviderSpec("huggingface", "Hugging Face Router", "cloud", "HF_TOKEN", "HF_INFERENCE_BASE_URL", "https://router.huggingface.co/v1", "api_key", ("hf",), "https://huggingface.co/settings/tokens", "Hugging Face Inference Providers router."),
    OptionalProviderSpec("nebius", "Nebius Token Factory", "cloud", "NEBIUS_API_KEY", "NEBIUS_BASE_URL", "https://api.studio.nebius.ai/v1", "api_key", ("nebius-token-factory",), "https://studio.nebius.ai", "Nebius AI Studio / Token Factory."),
    OptionalProviderSpec("novita", "Novita AI", "cloud", "NOVITA_API_KEY", "NOVITA_BASE_URL", "https://api.novita.ai/v3/openai", "api_key", (), "https://novita.ai", "Novita serverless LLM inference."),
    OptionalProviderSpec("nvidia", "NVIDIA NIM", "cloud", "NVIDIA_API_KEY", "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1", "api_key", ("nim",), "https://build.nvidia.com", "NVIDIA NIM hosted API catalog."),
    OptionalProviderSpec("mistral", "Mistral AI", "cloud", "MISTRAL_API_KEY", "MISTRAL_BASE_URL", "https://api.mistral.ai/v1", "api_key", (), "https://console.mistral.ai", "Mistral Large, Codestral, and Devstral models."),
    OptionalProviderSpec("cohere", "Cohere", "cloud", "COHERE_API_KEY", "COHERE_BASE_URL", "https://api.cohere.com/compatibility/v1", "api_key", (), "https://dashboard.cohere.com", "Cohere Command family via OpenAI-compatible API."),
    OptionalProviderSpec("perplexity", "Perplexity", "cloud", "PERPLEXITY_API_KEY", "PERPLEXITY_BASE_URL", "https://api.perplexity.ai", "api_key", ("pplx",), "https://www.perplexity.ai/settings/api", "Perplexity Sonar search-grounded models."),
    OptionalProviderSpec("minimax", "MiniMax", "cloud", "MINIMAX_API_KEY", "MINIMAX_BASE_URL", "https://api.minimax.chat/v1", "api_key", (), "https://www.minimax.io", "MiniMax text and reasoning models."),
    OptionalProviderSpec("moonshot", "Moonshot (Kimi)", "cloud", "MOONSHOT_API_KEY", "MOONSHOT_BASE_URL", "https://api.moonshot.ai/v1", "api_key", ("kimi",), "https://platform.moonshot.ai", "Moonshot Kimi models."),
    OptionalProviderSpec("kimi-coding", "Kimi Coding", "cloud", "KIMI_CODING_API_KEY", "KIMI_CODING_BASE_URL", "https://api.kimi.com/coding/v1", "api_key", ("kimi_coding",), "https://kimi.com", "Kimi dedicated coding endpoint."),
    OptionalProviderSpec("zai", "Z.AI (GLM)", "cloud", "ZAI_API_KEY", "ZAI_BASE_URL", "https://api.z.ai/api/paas/v4", "api_key", ("zhipu",), "https://z.ai", "Zhipu / Z.AI GLM model family."),
    OptionalProviderSpec("alibaba", "Alibaba DashScope", "cloud", "DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "api_key", ("dashscope", "alibaba-coding-plan"), "https://dashscope.console.aliyun.com", "Alibaba Cloud Qwen / DashScope OpenAI-compatible API."),
    OptionalProviderSpec("stepfun", "StepFun", "cloud", "STEPFUN_API_KEY", "STEPFUN_BASE_URL", "https://api.stepfun.com/v1", "api_key", (), "https://platform.stepfun.com", "StepFun multimodal and reasoning API."),
    OptionalProviderSpec("arcee", "Arcee AI", "cloud", "ARCEE_API_KEY", "ARCEE_BASE_URL", "https://conductor.arcee.ai/v1", "api_key", (), "https://arcee.ai", "Arcee Conductor model router."),
    OptionalProviderSpec("upstage", "Upstage Solar", "cloud", "UPSTAGE_API_KEY", "UPSTAGE_BASE_URL", "https://api.upstage.ai/v1/solar", "api_key", (), "https://console.upstage.ai", "Upstage Solar Pro models."),
    OptionalProviderSpec("xiaomi", "Xiaomi MiMo", "cloud", "XIAOMI_API_KEY", "XIAOMI_BASE_URL", "https://api.xiaomimimo.com/v1", "api_key", ("mimo",), "https://mimo.xiaomi.com", "Xiaomi MiMo reasoning and coding models."),
    OptionalProviderSpec("gmi", "GMI Cloud", "cloud", "GMI_API_KEY", "GMI_BASE_URL", "https://api.gmi-serving.com/v1", "api_key", (), "https://gmicloud.ai", "GMI Cloud inference endpoints."),
    OptionalProviderSpec("tencent-tokenhub", "Tencent TokenHub", "cloud", "TENCENT_TOKENHUB_API_KEY", "TENCENT_TOKENHUB_BASE_URL", "https://api.hunyuan.cloud.tencent.com/v1", "api_key", ("hunyuan",), "https://cloud.tencent.com", "Tencent Hunyuan / TokenHub OpenAI-compatible endpoint."),
    OptionalProviderSpec("meta-ai", "Meta Llama API", "cloud", "LLAMA_API_KEY", "LLAMA_API_BASE_URL", "https://api.llama.com/compat/v1", "api_key", ("llama-api",), "https://llama.developer.meta.com", "Meta hosted Llama API."),
    OptionalProviderSpec("baseten", "Baseten", "cloud", "BASETEN_API_KEY", "BASETEN_BASE_URL", "https://inference.baseten.co/v1", "api_key", (), "https://app.baseten.co", "Baseten dedicated & serverless model serving."),
    OptionalProviderSpec("chutes", "Chutes AI", "cloud", "CHUTES_API_KEY", "CHUTES_BASE_URL", "https://llm.chutes.ai/v1", "api_key", (), "https://chutes.ai", "Decentralized serverless LLM endpoints."),
    OptionalProviderSpec("featherless", "Featherless AI", "cloud", "FEATHERLESS_API_KEY", "FEATHERLESS_BASE_URL", "https://api.featherless.ai/v1", "api_key", (), "https://featherless.ai", "Serverless Hugging Face model catalog."),
    OptionalProviderSpec("byteplus", "BytePlus Ark", "cloud", "BYTEPLUS_API_KEY", "BYTEPLUS_BASE_URL", "https://ark.ap-southeast.bytepluses.com/api/v3", "api_key", ("volcengine",), "https://console.byteplus.com", "BytePlus ModelArk inference."),
    OptionalProviderSpec("sambanova", "SambaNova Cloud", "cloud", "SAMBANOVA_API_KEY", "SAMBANOVA_BASE_URL", "https://api.sambanova.ai/v1", "api_key", (), "https://cloud.sambanova.ai", "SambaNova RDU fast open-weights cloud."),
    OptionalProviderSpec("venice", "Venice AI", "cloud", "VENICE_API_KEY", "VENICE_BASE_URL", "https://api.venice.ai/api/v1", "api_key", (), "https://venice.ai", "Privacy-focused Venice AI inference."),
    OptionalProviderSpec("scaleway", "Scaleway Generative APIs", "cloud", "SCALEWAY_API_KEY", "SCALEWAY_BASE_URL", "https://api.scaleway.ai/v1", "api_key", (), "https://console.scaleway.com", "European sovereign Scaleway LLM endpoints."),
    OptionalProviderSpec("reka", "Reka AI", "cloud", "REKA_API_KEY", "REKA_BASE_URL", "https://api.reka.ai/v1", "api_key", (), "https://platform.reka.ai", "Reka multimodal models."),
    # Gateways & Enterprise Clouds
    OptionalProviderSpec("ai-gateway", "Vercel AI Gateway", "gateway", "AI_GATEWAY_API_KEY", "AI_GATEWAY_BASE_URL", "https://ai-gateway.vercel.sh/v1", "api_key", ("vercel-ai-gateway",), "https://vercel.com/ai-gateway", "Unified multi-model AI gateway."),
    OptionalProviderSpec("cloudflare-ai-gateway", "Cloudflare AI Gateway", "gateway", "CLOUDFLARE_AI_GATEWAY_TOKEN", "CLOUDFLARE_AI_GATEWAY_URL", "", "api_key", ("cf-ai-gateway",), "https://developers.cloudflare.com/ai-gateway/", "Cloudflare Workers / AI Gateway OpenAI-compat route (requires account base URL)."),
    OptionalProviderSpec("kilocode", "Kilo Code Gateway", "gateway", "KILOCODE_API_KEY", "KILOCODE_BASE_URL", "https://api.kilo.ai/api/gateway", "api_key", ("kilo",), "https://kilo.ai", "Kilo Code unified model gateway."),
    OptionalProviderSpec("opencode-zen", "OpenCode Zen", "gateway", "OPENCODE_ZEN_API_KEY", "OPENCODE_ZEN_BASE_URL", "https://opencode.ai/zen/v1", "api_key", ("opencode",), "https://opencode.ai", "OpenCode Zen curated coding router."),
    OptionalProviderSpec("commandcode", "CommandCode", "gateway", "COMMANDCODE_API_KEY", "COMMANDCODE_BASE_URL", "https://api.commandcode.ai/v1", "api_key", (), "https://commandcode.ai", "CommandCode model router."),
    OptionalProviderSpec("azure-foundry", "Azure AI Foundry", "gateway", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "", "api_key", ("azure", "azure-openai"), "https://ai.azure.com", "Azure AI Foundry / OpenAI deployments (requires endpoint URL + key)."),
    OptionalProviderSpec("vertex", "Google Vertex AI", "gateway", "VERTEX_API_KEY", "VERTEX_BASE_URL", "https://aiplatform.googleapis.com/v1/openapi", "api_key", ("google-vertex", "gcp-vertex"), "https://cloud.google.com/vertex-ai", "Google Cloud Vertex AI OpenAI-compatible endpoint."),
    OptionalProviderSpec("bedrock", "AWS Bedrock (OpenAI-Compat Gateway)", "gateway", "BEDROCK_API_KEY", "BEDROCK_BASE_URL", "", "api_key", ("amazon-bedrock",), "https://aws.amazon.com/bedrock/", "AWS Bedrock Mantle / OpenAI-compatible gateway URL."),
    OptionalProviderSpec("github-models", "GitHub Models", "gateway", "GITHUB_MODELS_TOKEN", "GITHUB_MODELS_BASE_URL", "https://models.inference.ai.azure.com", "api_key", ("github-copilot",), "https://github.com/marketplace/models", "GitHub Models inference catalog."),
    # Local OpenAI-Compatible Engines (key optional, loopback default)
    OptionalProviderSpec("lmstudio", "LM Studio (Local)", "local", "LMSTUDIO_API_KEY", "LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1", "local_optional_key", ("lm-studio",), "https://lmstudio.ai", "Local LM Studio OpenAI-compatible server."),
    OptionalProviderSpec("vllm", "vLLM (Local / LAN)", "local", "VLLM_API_KEY", "VLLM_BASE_URL", "http://127.0.0.1:8001/v1", "local_optional_key", (), "https://docs.vllm.ai", "Local vLLM OpenAI-compatible server."),
    OptionalProviderSpec("sglang", "SGLang (Local / LAN)", "local", "SGLANG_API_KEY", "SGLANG_BASE_URL", "http://127.0.0.1:30000/v1", "local_optional_key", (), "https://github.com/sgl-project/sglang", "Local SGLang OpenAI-compatible server."),
    OptionalProviderSpec("llamacpp-server", "llama.cpp Server (Local)", "local", "LLAMACPP_API_KEY", "LLAMACPP_BASE_URL", "http://127.0.0.1:8080/v1", "local_optional_key", ("llama-server",), "https://github.com/ggml-org/llama.cpp", "Local llama-server OpenAI-compatible endpoint."),
)

OPTIONAL_PROVIDER_BY_ID: dict[str, OptionalProviderSpec] = {}
for _spec in OPTIONAL_PROVIDER_SPECS:
    OPTIONAL_PROVIDER_BY_ID[_spec.id] = _spec
    for _alias in _spec.aliases:
        OPTIONAL_PROVIDER_BY_ID[_alias] = _spec


def is_optional_provider_configured(
    spec: OptionalProviderSpec,
    *,
    state_dir: Path | None = None,
) -> bool:
    """Return True only when explicit credentials/base URL exist (never silently enables)."""
    if spec.id == "nous":
        cred = (state_dir / "credentials" / "nous_portal.json") if state_dir else None
        return bool(nous_auth_status(cred_path=cred)["configured"])
    if spec.id == "google-ai-ultra":
        cred = (state_dir / "credentials" / "google_ai_ultra.json") if state_dir else None
        return bool(google_ultra_auth_status(cred_path=cred)["configured"])
    if spec.auth_type == "local_optional_key":
        # Local optional servers are only considered configured when their base URL env is explicitly set
        return bool(spec.base_url_env and os.environ.get(spec.base_url_env, "").strip())
    has_key = bool(spec.api_key_env and os.environ.get(spec.api_key_env, "").strip())
    base_url = (os.environ.get(spec.base_url_env, "") if spec.base_url_env else "") or spec.default_base_url
    return bool(has_key and base_url.strip())


def list_optional_providers_status(*, state_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return non-secret discovery inventory for all optional providers."""
    out: list[dict[str, Any]] = []
    for spec in OPTIONAL_PROVIDER_SPECS:
        base_url = (os.environ.get(spec.base_url_env, "") if spec.base_url_env else "") or spec.default_base_url
        out.append({
            **spec.to_dict(),
            "configured": is_optional_provider_configured(spec, state_dir=state_dir),
            "base_url": base_url.rstrip("/") if base_url else "",
        })
    return out


def resolve_optional_provider_model(
    model_id: str,
    *,
    state_dir: Path | None = None,
    timeout_s: float | None = None,
) -> OpenAICompatModel | None:
    """Resolve `<optional_provider>:<model>` into a real adapter; returns None if prefix unknown."""
    prefix, sep, bare = model_id.partition(":")
    if not sep:
        return None
    bare_low = bare.strip().lower()
    if bare_low == "cloud" or bare_low.endswith("-cloud"):
        return None
    spec = OPTIONAL_PROVIDER_BY_ID.get(prefix.strip().lower())
    if spec is None:
        return None
    if spec.id == "nous":
        cred = (state_dir / "credentials" / "nous_portal.json") if state_dir else None
        return build_nous_portal_model(model_id, cred_path=cred, timeout_s=timeout_s)
    if spec.id == "google-ai-ultra":
        cred = (state_dir / "credentials" / "google_ai_ultra.json") if state_dir else None
        return build_google_ultra_model(model_id, cred_path=cred, timeout_s=timeout_s)

    base_url = (os.environ.get(spec.base_url_env, "") if spec.base_url_env else "").strip() or spec.default_base_url
    if not base_url:
        raise ValueError(f"Provider '{spec.id}' requires {spec.base_url_env} to be configured.")
    api_key = os.environ.get(spec.api_key_env, "").strip() if spec.api_key_env else ""
    require_key = spec.auth_type != "local_optional_key"
    if require_key and not api_key:
        raise ValueError(f"Provider '{spec.id}' is not configured (missing {spec.api_key_env}).")
    extra = {} if timeout_s is None else {"timeout_s": timeout_s}
    return OpenAICompatModel(
        bare.strip(),
        api_key=api_key,
        base_url=base_url.rstrip("/"),
        require_api_key=require_key,
        **extra,
    )


__all__ = [
    "OPTIONAL_PROVIDER_BY_ID",
    "OPTIONAL_PROVIDER_SPECS",
    "OptionalProviderSpec",
    "is_optional_provider_configured",
    "list_optional_providers_status",
    "resolve_optional_provider_model",
]
