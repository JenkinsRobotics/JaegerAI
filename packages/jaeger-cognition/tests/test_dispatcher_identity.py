from jaeger_cognition.characters import compile_layered_system_prompt
from jaeger_cognition.identity import IdentityProfile, IdentityStore


def test_named_runtime_is_not_client_or_provider(tmp_path):
    store = IdentityStore(tmp_path)
    profile = store.update(ai_name="Kestrel", unit_id="", mission="Keep watch.")
    for prompt in (store.compile_system_prompt(), compile_layered_system_prompt(profile)):
        assert "You are Kestrel" in prompt
        assert "JaegerAI gateway" in prompt
        assert "Hermes iOS" in prompt
        assert "model provider" in prompt
        assert "Keep watch." in prompt
        assert "Unnamed first-boot" not in prompt


def test_unnamed_first_boot_still_unassigned():
    prompt = compile_layered_system_prompt(IdentityProfile(ai_name=""))
    assert "Unnamed first-boot" in prompt
    assert "You are Jaeger," not in prompt
