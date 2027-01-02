import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jaeger_gateway.market_plugins import system_diagnostics as plugin


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ctx = Mock(state_dir=self.root)
        plugin.register(ctx)
        args, kwargs = ctx.register_tool.call_args
        self.assertEqual(args[0], "system_diagnostics")
        self.assertIs(kwargs["read_only"], True)
        self.handler = args[1]
        ram = Mock()
        ram.virtual_memory.return_value = SimpleNamespace(
            available=2**30, total=4 * 2**30
        )
        for stub in (
            patch.dict(sys.modules, psutil=ram),
            patch.object(
                plugin.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=3, total=8),
            ),
            patch.object(plugin.time, "time", return_value=1700000000),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        http = patch.object(plugin, "HTTPConnection")
        self.http = http.start()
        self.addCleanup(http.stop)
        self.response = (
            self.http.return_value.getresponse.return_value.__enter__.return_value
        )
        self.response.status = 200
        self.response.read.return_value = (
            b'{"service":"jaeger-gateway","status":"ok","all_green":true,"ok":true}'
        )

    def fixture(self, name, data):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_healthy(self):
        self.fixture("run/gateway.lock", {"port": 8123, "token": "private-token"})
        self.fixture(
            "ios-renewal/devices.json",
            [
                {"expires": {"private-id": 1900000000}},
                {"expires": {"app-a": 1850000000, "app-b": 1800000000}},
            ],
        )
        result = self.handler({"url": "https://example.invalid"})
        metrics = result["metrics"]
        self.assertEqual(metrics["disk"]["free_bytes"], 3)
        self.assertEqual(metrics["memory"]["available_bytes"], 2**30)
        self.assertEqual(metrics["memory"]["total_bytes"], 4 * 2**30)
        self.assertEqual(metrics["gateway"], "healthy")
        self.assertEqual(
            metrics["signing"], {"status": "valid", "expires_at": 1800000000}
        )
        self.assertIn("UTC", result["markdown"])
        for secret in ("private-id", "private-token", str(self.root), "app-b"):
            self.assertNotIn(secret, json.dumps(result))
        self.http.assert_called_once_with("127.0.0.1", 8123, timeout=1)
        self.http.return_value.request.assert_called_once_with("GET", "/health")

    def test_missing(self):
        with (
            patch.dict(sys.modules, psutil=None),
            patch.object(plugin.shutil, "disk_usage", side_effect=OSError),
        ):
            result = self.handler({})
        self.http.assert_not_called()
        self.assertEqual(result["markdown"].count("unknown"), 4)
        self.assertIsNone(result["metrics"]["signing"]["expires_at"])

    def test_expired_and_no_redirect(self):
        self.fixture("run/gateway.lock", {"port": 8123})
        self.fixture(
            "ios-renewal/devices.json",
            [{"expires": {"old": 1600000000, "new": 1800000000}}],
        )
        self.response.status = 302
        result = self.handler({})
        self.assertEqual(result["metrics"]["signing"]["status"], "expired")
        self.assertIn("expired", result["markdown"])
        self.assertEqual(result["metrics"]["gateway"], "unhealthy")
        self.http.return_value.request.assert_called_once_with("GET", "/health")

    def test_http_success_alone_never_proves_health(self):
        self.fixture("run/gateway.lock", {"port": 8123, "pid": 42})
        for body, expected in [
            (
                {
                    "service": "jaeger-gateway",
                    "pid": 42,
                    "ok": True,
                    "sign_in_required": True,
                },
                "reachable",
            ),
            (
                {
                    "service": "jaeger-gateway",
                    "pid": 42,
                    "status": "degraded",
                    "all_green": False,
                },
                "degraded",
            ),
            ({"service": "unknown", "ok": True}, "unknown"),
            (
                {
                    "service": "jaeger-gateway",
                    "pid": 41,
                    "status": "ok",
                    "all_green": True,
                },
                "unknown",
            ),
            (None, "unknown"),
        ]:
            self.response.read.return_value = json.dumps(body).encode()
            self.assertEqual(self.handler({})["metrics"]["gateway"], expected)


def test_catalog_install_restart_disable_uninstall_reinstall(tmp_path):
    import pytest
    from jaeger_gateway import GatewayStore
    from jaeger_gateway.plugin_runtime import PluginRuntime
    from jaeger_gateway.workspace_extensions import (
        call_extension_tool,
        list_extension_tools,
    )

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    pid = "system-diagnostics"
    runtime = PluginRuntime(store)
    for _ in range(2):
        assert not runtime.install(pid)["enabled"]
        assert not list_extension_tools(runtime, plugin_id=pid)
        assert runtime.set_enabled(pid, True)["loaded"]
        runtime = PluginRuntime(store)
        result = call_extension_tool(runtime, pid, "system_diagnostics")
        assert result["output"]["metrics"]["disk"]["total_bytes"] > 0
        assert "System Diagnostics" in result["output"]["markdown"]
        runtime.set_enabled(pid, False)
        with pytest.raises(RuntimeError):
            call_extension_tool(runtime, pid, "system_diagnostics")
        runtime.uninstall(pid)
        assert not (tmp_path / "plugins" / pid).exists()
