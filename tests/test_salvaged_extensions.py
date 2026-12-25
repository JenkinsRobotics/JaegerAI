"""Aggregated verification suite for salvaged legacy Jenkins extensions.

Verifies manifest integrity, <500 LOC budget, real ``PluginRuntime`` loading,
``ExtensionSlotRegistry`` registration/hot-swap/fallback, tool execution,
and clean ``teardown()`` across all extensions under ``extensions/salvaged/``.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
_GATEWAY_SRC = str(REPO_ROOT / "packages" / "jaeger-gateway" / "src")
if _GATEWAY_SRC not in sys.path:
    sys.path.insert(0, _GATEWAY_SRC)

from jaeger_gateway import GatewayStore
from jaeger_gateway.extension_slots import ExtensionSlotRegistry
from jaeger_gateway.plugin_runtime import PluginRuntime

SALVAGED_ROOT = REPO_ROOT / "extensions" / "salvaged"

EXPECTED_EXTENSIONS: dict[str, dict[str, Any]] = {
    "mscript-choreography": {
        "slot_type": "orchestrator",
        "tools": {"parse_mscript", "step_mscript_timeline"},
        "legacy_repo": "jaeger-module-animation",
    },
    "gguf-model-inspector": {
        "slot_type": "engine",
        "tools": {"inspect_gguf_file", "estimate_gguf_memory"},
        "legacy_repo": "jaeger-module-omni",
    },
    "cad-svg-sketcher": {
        "slot_type": "connector",
        "tools": {"generate_cad_sketch", "list_cad_templates"},
        "legacy_repo": "sketch-of-the-day",
    },
}

REQUIRED_MANIFEST_KEYS = {
    "id",
    "name",
    "version",
    "description",
    "entry",
    "slot_type",
    "tools",
    "hooks",
    "license",
    "legacy_source",
}


def _pack_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _write_mini_gguf(path: Path) -> Path:
    buf = bytearray()
    buf += b"GGUF"
    buf += struct.pack("<I", 3)
    buf += struct.pack("<Q", 1)
    buf += struct.pack("<Q", 2)
    buf += _pack_str("general.architecture") + struct.pack("<I", 8) + _pack_str("llama")
    buf += _pack_str("general.name") + struct.pack("<I", 8) + _pack_str("Mini-Test-GGUF")
    buf += _pack_str("blk.0.attn_q.weight") + struct.pack("<I", 2) + struct.pack("<QQ", 128, 256) + struct.pack("<I", 12) + struct.pack("<Q", 0)
    path.write_bytes(bytes(buf))
    return path


def test_discover_and_validate_salvaged_manifests_and_loc_budget() -> None:
    discovered = sorted(p.name for p in SALVAGED_ROOT.iterdir() if p.is_dir() and not p.name.startswith("."))
    assert set(discovered) == set(EXPECTED_EXTENSIONS.keys())

    for plugin_id, expected in EXPECTED_EXTENSIONS.items():
        plugin_dir = SALVAGED_ROOT / plugin_id
        manifest_path = plugin_dir / "plugin.json"
        ext_path = plugin_dir / "extension.py"
        test_path = plugin_dir / "test_extension.py"
        assert manifest_path.is_file()
        assert ext_path.is_file()
        assert test_path.is_file()

        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        missing = REQUIRED_MANIFEST_KEYS - set(raw.keys())
        assert not missing, f"{plugin_id} missing keys: {missing}"
        assert raw["id"] == plugin_id
        assert raw["entry"] == "extension.py"
        assert raw["slot_type"] == expected["slot_type"]
        assert set(raw["tools"]) == expected["tools"]
        assert raw["legacy_source"]["repo"] == expected["legacy_repo"]
        assert isinstance(raw["legacy_source"]["files"], list) and raw["legacy_source"]["files"]

        for py_file in (ext_path, test_path):
            loc = len(py_file.read_text(encoding="utf-8").splitlines())
            assert loc < 500, f"{py_file} exceeds 500 LOC ({loc})"


def test_plugin_runtime_slots_tools_and_teardown(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    for plugin_id in EXPECTED_EXTENSIONS:
        shutil.copytree(SALVAGED_ROOT / plugin_id, plugins_dir / plugin_id)

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    slot_registry = ExtensionSlotRegistry(state_dir=tmp_path)
    slot_registry.register_default("orchestrator", "core-orchestrator", object(), description="core")
    slot_registry.register_default("engine", "core-engine", object(), description="core")
    slot_registry.register_default("connector", "core-connector", object(), description="core")

    runtime = PluginRuntime(store, plugins_dir=plugins_dir, slot_registry=slot_registry)

    # Enable all 3 salvaged extensions through real PluginRuntime
    for plugin_id, expected in EXPECTED_EXTENSIONS.items():
        state = runtime.set_enabled(plugin_id, True)
        assert state["enabled"] is True
        assert state["loaded"] is True
        assert state["healthy"] is True

        # Hot-swap slot to salvaged provider and verify resolution
        resolved = slot_registry.select_active(expected["slot_type"], plugin_id)
        assert resolved is not None
        assert resolved.name == plugin_id
        assert resolved.plugin_id == plugin_id

    # Exercise tools registered inside PluginRuntime's loaded contexts
    mscript_ctx = runtime._loaded["mscript-choreography"].context
    sim_out = mscript_ctx.tool_entries["step_mscript_timeline"].handler(
        {
            "source": (
                "[Resources start]\nK[1]: 'faces/smile.json'\n[Resources end]\n"
                "[Main start]\nBITMAP K[1] D[1.0]\n[Main end]\n"
            )
        }
    )
    assert sim_out["cue_count"] == 1
    assert sim_out["cues"][0]["args"]["asset_path"] == "faces/smile.json"

    gguf_ctx = runtime._loaded["gguf-model-inspector"].context
    mini_gguf = _write_mini_gguf(tmp_path / "mini.gguf")
    gguf_out = gguf_ctx.tool_entries["inspect_gguf_file"].handler({"path": str(mini_gguf)})
    assert gguf_out["architecture"] == "llama"
    assert gguf_out["quantization_distribution"] == {"Q4_K": 1}
    assert gguf_out["memory_estimate"]["fits_budget"] is True

    cad_ctx = runtime._loaded["cad-svg-sketcher"].context
    cad_out = cad_ctx.tool_entries["generate_cad_sketch"].handler({"template": "flange", "seed": 7})
    assert cad_out["template"] == "flange"
    assert cad_out["units"] == "mm"
    assert cad_out["svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"')

    # Disable all 3: verifies teardown() runs and ExtensionSlotRegistry reverts to core defaults
    for plugin_id, expected in EXPECTED_EXTENSIONS.items():
        disabled = runtime.set_enabled(plugin_id, False)
        assert disabled["enabled"] is False
        assert disabled["loaded"] is False
        reverted = slot_registry.resolve(expected["slot_type"])
        assert reverted is not None
        assert reverted.is_default is True
