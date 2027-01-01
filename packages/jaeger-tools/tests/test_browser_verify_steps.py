"""Test interactions against the deliverable, without cloned test pages."""

import pytest
from jaeger_tools import verify_local_page


@pytest.mark.parametrize("action", ["Open menu", "Change range", "Start animation"])
def test_direct_interaction_sequence(tmp_path, action):
    pytest.importorskip("playwright.sync_api")
    (tmp_path / "index.html").write_text(
        f'<button id="start" onclick="document.querySelector(\'#end\').hidden=false">{action}</button>'
        '<button hidden id="end" onclick="this.textContent=\'Done\'">Finish</button>'
    )
    result = verify_local_page(
        "index.html", workspace=tmp_path, click_selectors=["#start", "#end"], assert_text="Done",
    )
    assert result["ok"], result
    assert len(result["viewports"]) == 2
    assert all(v["clicks_completed"] == 2 for v in result["viewports"])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.html"]


@pytest.mark.parametrize("selectors", [["a"] * 7, [" "], "a", [None], ["a" * 513]])
def test_invalid_steps_rejected_before_launch(tmp_path, selectors):
    (tmp_path / "index.html").touch()
    with pytest.raises(ValueError, match="click_selectors"):
        verify_local_page("index.html", workspace=tmp_path, click_selectors=selectors)
