"""Connection identity is separate from the company behind a model family."""

import re

COMPANIES = {
    "codex": "OpenAI",
    "openai": "OpenAI",
    "gemini": "Google",
    "gemini-cli": "Google",
    "grok": "xAI",
    "xai-oauth": "xAI",
    "agy-gemini": "Google",
    "agy-claude": "Anthropic",
}
DIRECT = {"codex", "gemini", "gemini-cli", "grok", "xai-oauth", "openai"}
CODEX_ALIASES = ("openai-codex", "chatgpt", "chatgpt-codex")


def connection_info(model):
    slug = model.partition(":")[0]
    if slug in CODEX_ALIASES:
        slug = "codex"
    return {
        "company": COMPANIES.get(slug),
        "connection": slug,
        "room_eligible": slug in DIRECT and model.startswith(slug + ":"),
    }


def valid_locks(locks, ids):
    if (
        not isinstance(locks, dict)
        or len(ids) != 2
        or len(locks) != 2
        or set(ids) != set(locks)
    ):
        return False
    companies = set()
    for model in locks.values():
        if not isinstance(model, str) or not re.fullmatch(
            r"[a-z0-9-]+:[A-Za-z0-9._-]{1,128}", model
        ):
            return False
        info = connection_info(model)
        if not info["room_eligible"]:
            return False
        companies.add(info["company"])
    return len(companies) == 2
