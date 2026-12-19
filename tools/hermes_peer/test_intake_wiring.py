"""Registration wiring test: the plugin binds intake to the documented hook."""

import json
from unittest.mock import Mock

from . import intake
from .test_panel import KEY, SID


def test_register_binds_post_admission_hook(tmp_path, monkeypatch):
    root = tmp_path / "jaeger-peer"
    root.mkdir()
    (root / "settings.json").write_text(json.dumps(
        {"port": 1, "model": "test", "session": "sess_0123456789ab"}))
    ctx = Mock()
    # No gateway injector in this synthetic context: worker thread exits early,
    # but register() must still bind the intake hook.
    ctx._manager.home_path = str(tmp_path)
    ctx._manager.has_gateway_message_injector = False
    from . import __init__ as _mod  # noqa: F401 — loads the package module
    import sys
    plugin_init = sys.modules[__package__]
    plugin_init.register(ctx)
    hooks = ctx.register_hook.call_args_list
    assert any(c.args[0] == "post_gateway_admission" for c in hooks), (
        "passive intake is not bound to the documented plugin event"
    )
    handler = next(c.args[1] for c in hooks if c.args[0] == "post_gateway_admission")
    assert handler(session_key=KEY, message_id="m", text="[durable-task] T | C") is None
    # And it recorded a draft via the real ledger root.
    from .peer import Board
    b = Board(root)
    rows = b.db.execute("SELECT id,mode,state,wake FROM task").fetchall()
    assert len(rows) == 1 and rows[0]["mode"] == "intake" and rows[0]["state"] == "draft"
    b.db.close()
