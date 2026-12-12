"""Commands with an explicit working directory must never run in a fallback directory."""

import pytest
from jaeger_contracts import AutonomyMode
from jaeger_tools import ToolRegistry


def shell(project, directory, *, mode=AutonomyMode.WORKSPACE_SANDBOX):
    tools = ToolRegistry(workspace=project, autonomy_mode=mode)
    tools.register_shell_tool()
    return tools.execute(
        "shell", {"cwd": directory, "command": "echo marker > marker.txt"}
    )


@pytest.mark.parametrize(
    "directory", ["missing", "file.txt", "../other", "linked", "child "]
)
def test_invalid_or_unavailable_directory_does_not_run_the_command(tmp_path, directory):
    project = tmp_path / "project"
    project.mkdir()
    (project / "file.txt").write_text("file")
    (project / "child").mkdir()
    other = tmp_path / "other"
    other.mkdir()
    (project / "linked").symlink_to(other, target_is_directory=True)
    failed = shell(project, directory)
    assert not list(tmp_path.rglob("marker.txt")), (
        "command ran in an unintended directory"
    )
    assert not failed.ok and "directory" in failed.error
    assert "returncode" not in failed.metadata


def test_explicit_missing_directory_never_falls_back_in_full_access(tmp_path):
    failed = shell(tmp_path, "missing", mode=AutonomyMode.FULL_ACCESS)
    assert not (tmp_path / "marker.txt").exists()
    assert not failed.ok and "directory" in failed.error


def test_valid_directories_preserve_authorized_scope(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "child").mkdir()
    other = tmp_path / "other"
    other.mkdir()
    assert shell(project, "child").ok
    assert (project / "child" / "marker.txt").is_file()
    assert shell(project, str(other), mode=AutonomyMode.FULL_ACCESS).ok
    assert (other / "marker.txt").is_file()
    assert not (project / "marker.txt").exists()
