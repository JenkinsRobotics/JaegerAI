"""Qualification must validate the requested work independently of the worker."""
import copy
import hashlib

import pytest

from scripts import run_autonomy_soak as soak


def simulate(tmp_path, monkeypatch, fault):
    board = []

    def request(url, *, payload=None, **kwargs):
        if url.endswith("/health"):
            return {"ok": True, "all_green": True, "pid": 123}
        if payload:
            for i, spec in enumerate(copy.deepcopy(payload["items"])):
                path = spec["completion"]["artifacts"][0]
                artifact = tmp_path / path
                artifact.parent.mkdir(parents=True, exist_ok=True)
                if not i:
                    artifact.write_bytes(b"ok")
                    proof = {"status": "verified", "kind": "workspace_files", "artifacts": [
                        {"path": path, "size_bytes": 2, "sha256": hashlib.sha256(b"ok").hexdigest()}
                    ]}
                    if fault == "changed":
                        artifact.write_bytes(b"different")
                    if fault == "symlink":
                        target = tmp_path / "other"
                        artifact.rename(target)
                        artifact.symlink_to(target)
                else:
                    proof = {"status": "failed", "error": f"Expected artifact is missing, unreadable, or invalid: {path}"}
                    if fault == "written":
                        artifact.write_bytes(b"unexpected")
                    if fault == "unrelated":
                        proof["error"] = "quota exceeded"
                board.append(dict(spec, item_id=str(i), state="failed" if i else "done", verification=proof))
            if fault == "empty":
                return {"ok": True, "items": []}
            if fault == "duplicate":
                board[1]["item_id"] = board[0]["item_id"]
            return {"ok": True, "items": copy.deepcopy(board)}
        if fault == "missing":
            board[0]["completion"] = {}
        if fault == "swapped":
            board[0]["task_key"] = "other"
        return {"ok": True, "items": board}

    monkeypatch.setattr(soak, "_http_json", request)
    monkeypatch.setattr(soak, "_pid_metrics", lambda _: {"rss_mb": 10.0})
    return soak.run_soak(gateway="http://127.0.0.1:9988", workspace=tmp_path, count=1, bot_id="test",
                         timeout_s=30, poll_s=1, include_canary=True)


@pytest.mark.parametrize("fault", ["empty", "duplicate"])
def test_admission_must_cover_every_requested_task_once(tmp_path, monkeypatch, fault):
    with pytest.raises(RuntimeError, match="admission"):
        simulate(tmp_path, monkeypatch, fault)


@pytest.mark.parametrize("fault", ["missing", "changed", "symlink", "swapped", "written", "unrelated"])
def test_bad_completion_cannot_pass(tmp_path, monkeypatch, fault):
    result = simulate(tmp_path, monkeypatch, fault)
    assert not result["all_passed"]
    assert result["matched_expected"] == 1
    if fault not in {"written", "unrelated"}:
        assert result["false_completions"] == 1


def test_accept_valid_verification_and_missing_artifact_canary(tmp_path, monkeypatch):
    assert simulate(tmp_path, monkeypatch, None)["all_passed"]


@pytest.mark.parametrize("origin", ["http://localhost:1234", "http://127.0.0.1:1234/api", "https://example.com:1234"])
def test_local_auth_rejects_other_destinations(tmp_path, origin):
    with pytest.raises(ValueError, match="loopback"):
        soak._local_auth(origin, tmp_path)


def test_profile_must_match_and_redirects_are_disabled(tmp_path, monkeypatch):
    from jaeger_gateway import web_login

    monkeypatch.setattr(web_login, "local_client_headers", lambda state, port: {"test": "ok"} if port == 1234 else {})
    assert soak._local_auth("http://127.0.0.1:1234", tmp_path) == {"test": "ok"}
    with pytest.raises(RuntimeError, match="matching"):
        soak._local_auth("http://127.0.0.1:1235", tmp_path)
    assert soak._NoRedirect().redirect_request(None, None, 307, "", {}, "https://example.com") is None
