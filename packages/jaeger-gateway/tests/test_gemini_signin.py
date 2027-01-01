"""The Google Cloud OAuth helper cannot establish Google AI Ultra eligibility."""
from types import SimpleNamespace

import pytest
from jaeger_gateway.runtime_modules.model_visibility import (
    discover_google_ultra_models,
    subscription_provider_rows,
)
from jaeger_gateway.settings_providers import handle_providers_action
from jaeger_gateway.store import GatewayStore
from jaeger_models.google_ai_ultra import (
    GoogleSubscriptionAuthError,
    default_google_ultra_credentials_path,
    save_google_ultra_credentials,
)
from jaeger_models.optional_providers import (
    list_optional_providers_status,
    resolve_optional_provider_model,
)


def test_project_grant_never_enables_ultra_or_dispatch(tmp_path):
    path = default_google_ultra_credentials_path(tmp_path)
    record = {"access_token": "test-only", "scope": "https://www.googleapis.com/auth/generative-language",
              "chat_models": ["gemini-4-neon"]}
    save_google_ultra_credentials(record, path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert discover_google_ultra_models(tmp_path) == []
    rows = subscription_provider_rows(SimpleNamespace(state_dir=tmp_path), disconnected_ids=set())
    row = next(r for r in rows if r["id"] == "google-ai-ultra")
    assert not row["available"] and not row["connected"] and "eligible app" in row["detail"]
    inventory = list_optional_providers_status(state_dir=tmp_path)
    assert not next(r for r in inventory if r["id"] == "google-ai-ultra")["configured"]
    with pytest.raises(GoogleSubscriptionAuthError, match="eligible app"):
        resolve_optional_provider_model("google-ai-ultra:gemini-4-neon", state_dir=tmp_path)
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    for action in ("gemini_start", "gemini_status", "connect", "manage_key", "disconnect", "sign_out"):
        with pytest.raises(ValueError):
            handle_providers_action(store, action, {"provider": "google-ai-ultra"})
    assert path.exists()
