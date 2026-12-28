"""Hermes phone subscription grouping, mobile labels, and Codex/Grok reasoning effort."""

from __future__ import annotations


def _subscription_effort(slug: str, name: str):
    """Hermes wire effort for GPT Codex and xAI Grok, or None for other providers.

    Matches installed ``agent.reasoning_effort.codex_supported_efforts`` and the xAI
    branch of ``agent.transports.codex`` (``is_grok_46_family`` / ``grok_supports_reasoning_effort``).
    ``none`` stays off the slider; ``can_disable_reasoning`` carries that switch.
    Returns ``(reasoning, can_disable, efforts, persistent)``.
    """
    bare = str(name or "").strip().lower().rsplit("/", 1)[-1]
    if slug in ("codex", "chatgpt", "openai", "openai-codex", "openai-api", "chatgpt-codex"):
        return _codex_subscription_effort(bare)
    if slug in ("grok", "xai", "xai-oauth", "grok-oauth", "x-ai", "xai-grok-oauth"):
        return _grok_subscription_effort(bare)
    return None


def _codex_subscription_effort(raw: str):
    bare_900 = raw.removesuffix("-900k")
    no_disable = (
        raw in {"gpt-6-astra", "gpt-6-astra-900k"}
        or bare_900 in {"gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.3-astra"}
        or bare_900.startswith("gpt-6.1-sol")
    )
    persistent = bare_900 == "gpt-6.3-astra"
    with_max = ("low", "medium", "high", "xhigh", "max")
    if no_disable:
        return True, False, with_max, persistent
    if (
        "gpt-5.6" in raw
        or raw.startswith(("gpt-6-sol", "gpt-6-luna"))
        or raw in {"gpt-daybreak-blue-latest", "gpt-daybreak-blue-latest-900k"}
    ):
        return True, True, with_max, False
    return True, True, ("low", "medium", "high", "xhigh"), False


def _grok_subscription_effort(raw: str):
    if any(tok in raw for tok in ("non-reasoning", "non_reasoning")):
        return False, False, (), False
    # grok-4.7 is newer than the allowlist and 400s on reasoning.effort.
    allow = ("grok-3-mini", "grok-4.20-multi-agent", "grok-4.3", "grok-4.5", "grok-4.6")
    if not any(raw.startswith(prefix) for prefix in allow):
        return True, False, (), False
    if raw == "grok-4.6" or raw.startswith("grok-4.6-"):
        return True, False, ("low", "medium", "high", "xhigh"), False
    return True, False, ("low", "medium", "high"), False


_HERMES_SUBSCRIPTION_GROUPS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "xai": ("xAI Grok", "Direct API or SuperGrok / Premium+ OAuth", ("xai", "xai-oauth")),
    "openai": ("OpenAI", "ChatGPT/Codex subscription or direct OpenAI API", ("openai-codex", "openai-api")),
}
_HERMES_SUBSCRIPTION_LABELS: dict[str, str] = {
    "openai-codex": "ChatGPT or Codex Subscription",
    "openai-api": "OpenAI API",
    "xai-oauth": "xAI Grok OAuth (SuperGrok / Premium+)",
    "xai": "xAI",
}
_JAEGER_TO_HERMES_MEMBER: dict[str, tuple[str, str]] = {
    "codex": ("openai", "openai-codex"),
    "openai-codex": ("openai", "openai-codex"),
    "chatgpt": ("openai", "openai-codex"),
    "chatgpt-codex": ("openai", "openai-codex"),
    "openai": ("openai", "openai-api"),
    "openai-api": ("openai", "openai-api"),
    "xai": ("xai", "xai"),
    "xai-oauth": ("xai", "xai-oauth"),
    "grok": ("xai", "xai-oauth"),
    "grok-oauth": ("xai", "xai-oauth"),
    "x-ai": ("xai", "xai"),
    "xai-grok-oauth": ("xai", "xai-oauth"),
}


def _annotate_subscription_row(item: dict) -> None:
    mapped = _JAEGER_TO_HERMES_MEMBER.get(str(item.get("slug") or ""))
    if not mapped:
        return
    group_id, hermes_slug = mapped
    label, description, _members = _HERMES_SUBSCRIPTION_GROUPS[group_id]
    item["group_id"] = group_id
    item["group_label"] = label
    item["group_description"] = description
    item["hermes_slug"] = hermes_slug
    item["label"] = _HERMES_SUBSCRIPTION_LABELS[hermes_slug]


def _subscription_groups(rows: list[dict]) -> list[dict]:
    """Fold Codex and xAI rows the way Hermes ``group_providers`` folds picker rows."""
    order: list[str] = []
    for row in rows:
        mapped = _JAEGER_TO_HERMES_MEMBER.get(str(row.get("slug") or ""))
        if mapped and mapped[0] not in order:
            order.append(mapped[0])
    groups: list[dict] = []
    for group_id in order:
        label, description, member_order = _HERMES_SUBSCRIPTION_GROUPS[group_id]
        buckets: dict[str, list[str]] = {member: [] for member in member_order}
        for row in rows:
            mapped = _JAEGER_TO_HERMES_MEMBER.get(str(row.get("slug") or ""))
            if mapped and mapped[0] == group_id:
                buckets[mapped[1]].append(str(row["slug"]))
        members: list[str] = []
        for hermes_member, slugs in buckets.items():
            from .phone_catalog import _provider_sort_key

            slugs.sort(key=lambda slug: (0 if slug == hermes_member else 1, _provider_sort_key(slug)))
            members.extend(slugs)
        present_members = [member for member, slugs in buckets.items() if slugs]
        if len(present_members) > 1:
            groups.append({
                "kind": "group",
                "group_id": group_id,
                "label": label,
                "description": description,
                "members": members,
            })
            continue
        slug = members[0]
        hermes_slug = _JAEGER_TO_HERMES_MEMBER[slug][1]
        groups.append({
            "kind": "single",
            "slug": slug,
            "group_id": group_id,
            "hermes_slug": hermes_slug,
            "label": _HERMES_SUBSCRIPTION_LABELS[hermes_slug],
            "group_label": label,
            "description": description,
        })
    return groups


def _mobile_model_label(bare: str) -> str:
    low = bare.lower()
    if low.startswith("gpt-"):
        return "GPT-" + bare[4:]
    if low.startswith("grok-"):
        words = [word if word[:1].isdigit() else word.capitalize() for word in bare[5:].replace("-", " ").split()]
        return "Grok " + " ".join(words)
    return bare


def listed_models(data) -> list:
    """models.list rows: inventory fields plus Codex/Grok group, label, and effort."""
    from .phone_catalog import _extract_slug_and_bare, _model_caps_for_phone

    listed = []
    for model in (data or {}).get("models") or ():
        if not isinstance(model, dict):
            listed.append(model)
            continue
        item = dict(model)
        extracted = _extract_slug_and_bare(model)
        if extracted:
            slug, bare = extracted
            if slug in _JAEGER_TO_HERMES_MEMBER:
                group_id, hermes_slug = _JAEGER_TO_HERMES_MEMBER[slug]
                item["label"] = _mobile_model_label(bare)
                item["group_id"] = group_id
                item["group_label"] = _HERMES_SUBSCRIPTION_GROUPS[group_id][0]
                item["hermes_slug"] = hermes_slug
                item["capabilities"] = _model_caps_for_phone(data, slug, bare)
        listed.append(item)
    return listed
