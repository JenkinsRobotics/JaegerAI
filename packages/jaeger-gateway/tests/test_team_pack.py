"""Team packs moved out of the retired jaeger-rooms package (parity map C2)."""

from __future__ import annotations

import pytest

from jaeger_gateway.team_pack import TeamPack, TeamPackError, install_team_pack, parse_team_pack, render_team_pack

_PACK = """---
name: Ops Team
description: Ops specialists
lead: ops
bots:
  - id: ops
    name: Ops
    specialty: NAS and services
rooms:
  - name: Legacy Room
routines:
  - name: Morning check
    bot_id: ops
    instruction: Check the NAS
    cron_expr: "0 8 * * *"
---

# Playbook
Keep the NAS healthy.
"""


def test_team_pack_roundtrip_ignores_legacy_rooms() -> None:
    pack = parse_team_pack(_PACK)
    assert pack.name == "Ops Team" and pack.lead == "ops"
    assert [b["id"] for b in pack.bots] == ["ops"]
    assert not hasattr(pack, "rooms")
    rendered = render_team_pack(pack)
    assert "rooms" not in rendered
    assert parse_team_pack(rendered).to_dict() == pack.to_dict()


def test_install_team_pack_installs_bots_and_routines_only() -> None:
    bots: list[dict] = []

    class Routine:
        def __init__(self, **kw):
            self.kw = kw

        def to_dict(self):
            return dict(self.kw)

    class Routines:
        def save_routine(self, **kw):
            return Routine(**kw)

    out = install_team_pack(parse_team_pack(_PACK), bot_upserter=bots.append, routine_store=Routines())
    assert out["ok"] is True and out["bots"] == ["ops"]
    assert "rooms" not in out
    assert out["routines"][0]["name"] == "Morning check"
    assert bots[0]["is_chief"] is True


def test_invalid_team_pack_raises_team_pack_error() -> None:
    with pytest.raises(TeamPackError) as err:
        parse_team_pack("no frontmatter")
    assert err.value.code == "invalid_team_pack" and err.value.status == 400
    assert isinstance(TeamPack(name="x"), TeamPack)
