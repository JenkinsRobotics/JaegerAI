import logging
import re

from jaeger_models import model_capabilities
from jaeger_models.antigravity_cli import strip_agy_effort_suffix

_log = logging.getLogger(__name__)

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,126}$")
_SMART_DASH_FLAG_RE = re.compile(r"[\u2012\u2013\u2014\u2015](provider|reasoning|global|session|refresh|once|fast)")

_PROVIDER_PRIORITY: tuple[str, ...] = (
    "codex",
    "chatgpt",
    "xai-oauth",
    "grok",
    "agy-gemini",
    "agy-claude",
    "agy-acp",
    "omlx",
    "gguf",
    "ollama_cloud",
    "ollama",
    "openai",
    "anthropic",
    "gemini",
    "openrouter",
    "xai",
)

_PROVIDER_ALIASES: dict[str, tuple[str, ...]] = {
    "openai-codex": ("codex", "chatgpt", "openai"),
    "openai": ("codex", "openai", "chatgpt"),
    "chatgpt": ("codex", "chatgpt"),
    "chatgpt-codex": ("codex", "chatgpt"),
    "xai": ("xai-oauth", "grok", "xai"),
    "x-ai": ("xai-oauth", "grok", "xai"),
    "grok-oauth": ("xai-oauth", "grok"),
    "xai-grok-oauth": ("xai-oauth", "grok"),
    "omlx_local": ("omlx",),
    "ollama_local": ("ollama",),
    "ollama-cloud": ("ollama_cloud",),
    "antigravity": ("agy-gemini", "agy-acp", "agy-claude", "agy"),
    "google": ("agy-gemini", "gemini", "gemini-cli"),
    "anthropic": ("agy-claude", "claude", "anthropic"),
}


def _ok(s):
    return isinstance(s, str) and _ID.fullmatch(s) is not None and ".." not in s and "//" not in s


def _ok_model(s):
    return (
        isinstance(s, str)
        and _MODEL_ID.fullmatch(s) is not None
        and ".." not in s
        and "//" not in s
        and not s.startswith("/")
        and not s.endswith("/")
    )


def _parts(mid):
    if not isinstance(mid, str) or ":" not in mid:
        return None
    a, b = mid.split(":", 1)
    return (a, b) if _ok(a) and _ok_model(b) else None


def _label(v):
    if not isinstance(v, str) or not v or len(v) > 80:
        return None
    if any(c in v for c in "\\:\n\r\t") or ".." in v or "://" in v or "//" in v:
        return None
    if not v.isascii() or any(ord(c) < 32 for c in v):
        return None
    return v


def _provider_sort_key(slug: str) -> tuple[int, str]:
    try:
        return (_PROVIDER_PRIORITY.index(slug), slug)
    except ValueError:
        return (len(_PROVIDER_PRIORITY), slug)

def skills(rows):
    seen, names = set(), []
    for row in rows or ():
        if not isinstance(row, dict) or row.get("security_verdict") != "safe":
            continue
        n = row.get("name")
        if not _ok(n) or n in seen:
            continue
        seen.add(n)
        names.append(n)
    return [{"name": n, "description": "", "category": "Jaeger", "enabled": True} for n in sorted(names)]

_AGY_PROVIDERS = frozenset({"agy", "agy-gemini", "agy-claude", "agy-acp"})


def _display_bare_model(slug: str, bare: str) -> str:
    """Collapse Antigravity effort suffixes (`-low/-medium/-high/-xhigh`) to the clean base model name."""
    if slug in _AGY_PROVIDERS:
        base, _eff = strip_agy_effort_suffix(bare)
        return base or bare
    return bare


def options(data, selected):
    groups, labels = {}, {}
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict) or m.get("chat_capable") is not True:
            continue
        p = _parts(m.get("id"))
        if not p:
            continue
        if m.get("provider") == "ollama_cloud":
            slug, bare = "ollama_cloud", m["id"]
        else:
            slug, bare = p
            bare = _display_bare_model(slug, bare)
        bucket = groups.setdefault(slug, [])
        if bare not in bucket:
            bucket.append(bare)
        if slug not in labels:
            lab = _label(m.get("provider_label"))
            if lab:
                labels[slug] = lab
    sel = (("ollama_cloud", selected) if selected in groups.get("ollama_cloud", ())
           else _parts(selected))
    cur_p, cur_m = ("", "") if not sel else (sel[0], _display_bare_model(sel[0], sel[1]))
    if sel:
        bucket = groups.setdefault(cur_p, [])
        if cur_m not in bucket:
            bucket.append(cur_m)
    providers = []
    for slug in sorted(groups, key=_provider_sort_key):
        # Preserve curated newest-first catalog ordering instead of alphabetical scrambling.
        mods = list(groups[slug])
        providers.append({"slug": slug, "name": labels.get(slug, slug), "is_current": slug == cur_p, "models": mods, "total_models": len(mods)})
    return {"model": cur_m, "provider": cur_p, "providers": providers}

_CLOUD_PROVIDERS = frozenset({
    "ollama_cloud",
    "openai",
    "anthropic",
    "gemini",
    "openrouter",
    "chatgpt",
    "codex",
    "agy",
    "agy-gemini",
    "agy-claude",
    "agy-acp",
    "xai",
    "xai-oauth",
    "grok",
    "claude",
    "gemini-cli",
})


def local_choice(data, provider, model):
    if not _ok(provider) or not _ok_model(model) or provider not in ("omlx", "gguf", "ollama"):
        raise ValueError("invalid")
    want = "%s:%s" % (provider, model)
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict):
            continue
        if m.get("id") == want and m.get("chat_capable") is True and m.get("is_cloud") is False:
            return want
    raise ValueError("unmatched")


def _resolve_provider_slug(data, slug: str, model: str = "") -> str:
    """Resolve provider aliases (`openai-codex` -> `codex`, `xai` -> `xai-oauth`/`grok`, `omlx_local` -> `omlx`)."""
    clean = str(slug or "").strip()
    if not clean:
        return clean
    present_slugs: set[str] = set()
    models_by_slug: dict[str, set[str]] = {}
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict) or m.get("chat_capable") is not True:
            continue
        p = _parts(m.get("id"))
        if not p:
            continue
        row_slug = "ollama_cloud" if m.get("provider") == "ollama_cloud" else p[0]
        row_bare = m["id"] if row_slug == "ollama_cloud" else p[1]
        present_slugs.add(row_slug)
        bucket = models_by_slug.setdefault(row_slug, set())
        bucket.add(row_bare)
        if row_slug in _AGY_PROVIDERS:
            bucket.add(_display_bare_model(row_slug, row_bare))
    norm_model = strip_agy_effort_suffix(model)[0] if model else ""
    if clean in present_slugs and (
        not model or model in models_by_slug.get(clean, ()) or norm_model in models_by_slug.get(clean, ())
    ):
        return clean
    for candidate in _PROVIDER_ALIASES.get(clean.lower(), ()):
        if candidate in present_slugs and (
            not model or model in models_by_slug.get(candidate, ()) or norm_model in models_by_slug.get(candidate, ())
        ):
            return candidate
    for candidate in _PROVIDER_ALIASES.get(clean.lower(), ()):
        if candidate in present_slugs:
            return candidate
    return clean


def selectable_choice(data, provider, model):
    """Validate a chat-capable model choice across local runtimes and configured cloud providers."""
    provider = _resolve_provider_slug(data, provider, model)
    if not _ok(provider):
        raise ValueError("invalid")
    if provider in ("omlx", "gguf", "ollama"):
        return local_choice(data, provider, model)
    if provider not in _CLOUD_PROVIDERS:
        raise ValueError("invalid")
    if not isinstance(model, str) or not model or len(model) > 128 or ".." in model or "//" in model:
        raise ValueError("invalid")
    candidates = {model} if provider == "ollama_cloud" else {f"{provider}:{model}", model}
    if model.lower().endswith("-900k"):
        base_ctx = model[:-5]
        if base_ctx:
            candidates.add(base_ctx)
            if provider != "ollama_cloud":
                candidates.add(f"{provider}:{base_ctx}")
    norm_model = _display_bare_model(provider, model)
    if provider in _AGY_PROVIDERS and norm_model:
        candidates.add(f"{provider}:{norm_model}")
        candidates.add(norm_model)
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict) or m.get("chat_capable") is not True:
            continue
        if m.get("available") is False:
            continue
        mid = str(m.get("id") or "")
        mprov = str(m.get("provider") or "")
        if mid in candidates and (provider == mprov or mid.startswith(f"{provider}:")):
            return mid
        if provider in _AGY_PROVIDERS and (provider == mprov or mid.startswith(f"{provider}:")):
            mparts = _parts(mid)
            if mparts and _display_bare_model(provider, mparts[1]) == norm_model:
                return f"{provider}:{norm_model}" if mparts[1] == norm_model else mid
    raise ValueError("unmatched")


def _model_caps_for_phone(data, slug: str, name: str) -> dict:
    """Return Hermes iOS model capabilities (`fast`, `reasoning`, `can_disable_reasoning`, `reasoning_efforts`)."""
    norm_name = _display_bare_model(slug, name)
    target_ids = {name} if slug == "ollama_cloud" else {f"{slug}:{name}", name, f"{slug}:{norm_name}", norm_name}
    raw_caps = None
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        mparts = _parts(mid)
        matched = mid in target_ids or (
            slug in _AGY_PROVIDERS and mparts is not None and mparts[0] == slug
            and _display_bare_model(slug, mparts[1]) == norm_name
        )
        if matched and isinstance(m.get("capabilities"), dict):
            raw_caps = m["capabilities"]
            break
    if raw_caps is None:
        raw_caps = model_capabilities(f"{slug}:{norm_name}" if slug and ":" not in norm_name else norm_name, provider=slug)
    reasoning = bool(raw_caps.get("reasoning", True))
    entry = {
        "fast": bool(raw_caps.get("fast", False)),
        "reasoning": reasoning,
    }
    if reasoning:
        entry["can_disable_reasoning"] = bool(raw_caps.get("can_disable_reasoning", True))
        if norm_name.lower().startswith("gpt-6.3-astra"):
            entry["persistent_reasoning"] = True
        efforts = raw_caps.get("reasoning_efforts")
        if isinstance(efforts, (list, tuple)) and efforts:
            # Never emit "none" as a slider stop; off/on is governed by `can_disable_reasoning`.
            cleaned = [str(e) for e in efforts if str(e).strip().lower() != "none"]
            if slug in ("codex", "chatgpt", "openai", "openai-codex") and norm_name.lower().startswith("gpt-6"):
                for lvl in ("minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
                    if lvl not in cleaned:
                        cleaned.append(lvl)
                order = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
                cleaned = [lvl for lvl in order if lvl in cleaned]
            if cleaned:
                entry["reasoning_efforts"] = cleaned
    return entry


def picker(data, selected):
    result = dict(options(data, selected))
    usage_by_slug = {}
    for m in (data or {}).get("models") or ():
        if not isinstance(m, dict):
            continue
        p = _parts(m.get("id"))
        slug = "ollama_cloud" if m.get("provider") == "ollama_cloud" else (p[0] if p else "")
        u = m.get("provider_usage")
        if slug and slug not in usage_by_slug and isinstance(u, dict) and isinstance(u.get("remaining_percent"), (int, float)):
            usage_by_slug[slug] = {
                "remaining_percent": float(u["remaining_percent"]),
                **({"resets_at": str(u["resets_at"])} if u.get("resets_at") else {}),
            }
    rows = []
    for row in result.get("providers") or []:
        item = dict(row)
        slug = item.get("slug")
        models = list(item.get("models") or [])
        selectable = []
        for name in models:
            try:
                selectable_choice(data, slug, name)
            except ValueError:
                _log.debug("Skipping non-selectable model %r for provider %r", name, slug)
                continue
            selectable.append(name)
        item["selectable_models"] = selectable
        item["authenticated"] = bool(selectable)
        if slug in usage_by_slug:
            item["usage"] = usage_by_slug[slug]
        item["capabilities"] = {
            name: _model_caps_for_phone(data, slug, name) for name in models
        }
        rows.append(item)
    result["providers"] = rows
    return result

def _preferred_provider_slug(model: str, candidates: list[str]) -> str:
    """Resolve an unqualified bare model name deterministically when multiple providers offer it."""
    lm = (model or "").strip().lower()
    if lm.startswith(("gpt-", "o1", "o3", "o4")):
        order = ("codex", "chatgpt", "openai", "grok", "agy-acp")
    elif lm.startswith("grok-"):
        order = ("grok", "xai-oauth", "xai")
    elif lm.startswith("claude-"):
        order = ("agy-acp", "agy-claude", "claude", "anthropic")
    elif lm.startswith("gemini-"):
        order = ("agy-acp", "agy-gemini", "gemini-cli", "gemini")
    else:
        order = ("codex", "grok", "agy-acp", "agy-gemini", "agy-claude", "omlx", "gguf", "ollama_cloud")
    for pref in order:
        if pref in candidates:
            return pref
    return candidates[0]


def _parse_choice_tokens(raw: str) -> tuple[str | None, list[str]]:
    """Tokenize a Hermes model-switch string into (flag_provider, positional_tokens)."""
    normalized = _SMART_DASH_FLAG_RE.sub(r"--\1", raw or "")
    flag_provider: str | None = None
    positionals: list[str] = []
    tokens = normalized.split()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if not token.startswith("-"):
            positionals.append(token)
            i += 1
            continue
        if token in (
            "--session",
            "--global",
            "--once",
            "--fast",
            "--no-fast",
            "--no-reasoning",
            "--refresh",
            "--force-refresh",
        ):
            i += 1
            continue
        if token == "--reasoning":
            i += 1
            if i >= len(tokens) or tokens[i].startswith("-"):
                raise ValueError("missing --reasoning value")
            i += 1
            continue
        if token.startswith("--reasoning="):
            i += 1
            continue
        if token in ("--provider", "-p"):
            i += 1
            if i >= len(tokens) or tokens[i].startswith("-"):
                raise ValueError("missing --provider value")
            slug = tokens[i]
        elif token.startswith("--provider="):
            slug = token.split("=", 1)[1]
            if not slug:
                raise ValueError("missing --provider value")
        else:
            raise ValueError("unsafe flag: %s" % token)
        if flag_provider is not None:
            raise ValueError("conflicting providers")
        flag_provider = slug
        i += 1
    return flag_provider, positionals


def parse_choice(data, params):
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError("params must be a dict")
    raw = params.get("value")
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        raise ValueError("params value must be a string")
    if not raw.isprintable():
        raise ValueError("invalid choice")
    declared = params.get("provider")
    if declared is not None and not isinstance(declared, str):
        raise ValueError("params provider must be a string")
    if declared is not None:
        declared = declared.strip()
        if not declared:
            raise ValueError("empty provider")

    flag_provider, positionals = _parse_choice_tokens(raw)

    if len(positionals) > 1:
        raise ValueError("invalid choice")
    token = positionals[0] if positionals else ""
    prefix = None
    model = token
    # Preserve `name:cloud` Ollama Cloud tags when provider is explicitly ollama_cloud or suffix is cloud.
    if token and ":" in token:
        left, right = token.split(":", 1)
        if not left or not right:
            raise ValueError("invalid choice")
        if declared == "ollama_cloud" or flag_provider == "ollama_cloud" or right.endswith("cloud"):
            prefix = "ollama_cloud"
            model = token
        else:
            prefix, model = left, right
    elif token and "/" in token and declared != "openrouter" and flag_provider != "openrouter":
        left, right = token.split("/", 1)
        left_low = left.strip().lower()
        if left and right and (
            left_low in _CLOUD_PROVIDERS
            or left_low in ("omlx", "gguf")
            or left_low in _PROVIDER_ALIASES
        ):
            prefix, model = left, right

    sources = [_resolve_provider_slug(data, p, model) for p in (declared, flag_provider, prefix) if p]
    if sources and any(p != sources[0] for p in sources):
        raise ValueError("conflicting providers")
    slug = sources[0] if sources else None
    if not model:
        raise ValueError("invalid choice")

    if slug is None:
        seen = []
        norm_model = strip_agy_effort_suffix(model)[0]
        for row in (options(data, None).get("providers") or []):
            names = row.get("models") or []
            row_slug = row.get("slug")
            if model in names or (row_slug in _AGY_PROVIDERS and norm_model in names):
                if row_slug and row_slug not in seen:
                    seen.append(row_slug)
        if len(seen) > 1:
            slug = _preferred_provider_slug(model, seen)
        elif len(seen) == 1:
            slug = seen[0]
        else:
            raise ValueError("invalid choice")

    return selectable_choice(data, slug, model)

def provider_config(pick):
    return {
        "model": pick["model"],
        "provider": pick["provider"],
        "providers": [
            {
                "id": row["slug"],
                "label": row["name"],
                "aliases": [],
                "authenticated": row["authenticated"],
            }
            for row in pick.get("providers") or []
        ],
    }
