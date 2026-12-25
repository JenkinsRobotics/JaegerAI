"""Tests for bounded document attachment upload service and Gateway routes."""

from __future__ import annotations

import base64
import builtins
import io
import zipfile
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.runtime_modules.document_upload_service import (
    DocumentUploadError,
    DocumentUploadService,
    extract_pdf_text_optional,
    sanitize_filename,
)
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub


def _build_minimal_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    xml_paras = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{xml_paras}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


def _make_gateway_app(tmp_path: Path, *, auth: GatewayAuthPolicy | None = None) -> Any:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda _sid, _prompt, _gen, _hub, _imgs: {"reply": "ok"},
    )
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, auth=auth)

    async def _cleanup(_app: Any) -> None:
        coordinator.close()

    app.on_cleanup.append(_cleanup)
    return app


def test_sanitize_filename_blocks_traversal_and_bad_extensions() -> None:
    assert sanitize_filename("notes/report.md") == ("report.md", ".md")
    assert sanitize_filename("My Spec (v2).DOCX") == ("My Spec _v2_.docx", ".docx")

    with pytest.raises(DocumentUploadError) as exc_trav:
        sanitize_filename("../../etc/passwd.txt")
    assert exc_trav.value.code == "path_traversal"

    with pytest.raises(DocumentUploadError) as exc_ext:
        sanitize_filename("malware.exe")
    assert exc_ext.value.code == "unsupported_extension"


def test_service_docx_stdlib_extraction_and_credential_redaction(tmp_path: Path) -> None:
    svc = DocumentUploadService(tmp_path / "state")
    try:
        docx_bytes = _build_minimal_docx([
            "Architecture Summary",
            "Do not leak AKIAIOSFODNN7EXAMPLE in prompts.",
        ])
        rec = svc.upload(session_id="sess_1", filename="design.docx", data=docx_bytes)
        assert rec["extraction_status"] == "ok"
        assert rec["credentials_detected"] is True
        assert "aws_key" in rec["credential_kinds"]
        assert "Architecture Summary" in rec["preview"]
        assert "AKIAIOSFODNN7EXAMPLE" not in rec["preview"]
        assert "[REDACTED:aws_key]" in rec["preview"]

        full = svc.get_attachment("sess_1", rec["attachment_id"])
        assert full is not None
        assert "AKIAIOSFODNN7EXAMPLE" not in full["extracted_text"]
    finally:
        svc.close()


def test_service_rejects_oversize_and_binary_null_bytes(tmp_path: Path) -> None:
    svc = DocumentUploadService(tmp_path / "state", max_file_bytes=64)
    try:
        with pytest.raises(DocumentUploadError) as exc_big:
            svc.upload(session_id="sess_1", filename="big.txt", data=b"a" * 65)
        assert exc_big.value.status == 413

        with pytest.raises(DocumentUploadError) as exc_bin:
            svc.upload(session_id="sess_1", filename="fake.txt", data=b"hello\x00world")
        assert exc_bin.value.code == "binary_null_bytes"
    finally:
        svc.close()


def test_pdf_fallback_honest_message_when_optional_parsers_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def _blocked_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"pypdf", "pdfplumber"}:
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)
    outcome = extract_pdf_text_optional(b"%PDF-1.4\n%%EOF\n")
    assert outcome.status == "parser_unavailable"
    assert outcome.text == ""
    assert "pypdf" in outcome.notice and "pdfplumber" in outcome.notice


@pytest.mark.asyncio
async def test_gateway_attachment_routes_json_multipart_and_auth(tmp_path: Path) -> None:
    auth = GatewayAuthPolicy(
        allow_loopback_unauthenticated=False,
        tokens={"owner-secret-tok": "owner:api"},
    )
    app = _make_gateway_app(tmp_path, auth=auth)

    async with TestClient(TestServer(app)) as client:
        # Unauthenticated request is rejected
        unauth = await client.get("/v1/sessions/sess_alpha/attachments")
        assert unauth.status == 401

        headers = {"Authorization": "Bearer owner-secret-tok"}

        # 1. JSON base64 upload
        payload_b64 = base64.b64encode(b"# Heading\nHello from markdown.").decode("ascii")
        resp_json = await client.post(
            "/v1/sessions/sess_alpha/attachments",
            headers=headers,
            json={"filename": "notes.md", "content_base64": payload_b64},
        )
        assert resp_json.status == 201
        body_json = await resp_json.json()
        assert body_json["ok"] is True
        assert body_json["attachment"]["filename"] == "notes.md"
        assert "Hello from markdown." in body_json["attachment"]["preview"]

        # 2. Multipart upload with .docx
        docx_bytes = _build_minimal_docx(["Quarterly plan", "Action items"])
        form = aiohttp.FormData()
        form.add_field(
            "file",
            docx_bytes,
            filename="plan.docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        resp_mp = await client.post(
            "/v1/sessions/sess_alpha/attachments",
            headers=headers,
            data=form,
        )
        assert resp_mp.status == 201
        body_mp = await resp_mp.json()
        assert body_mp["ok"] is True
        assert body_mp["attachment"]["filename"] == "plan.docx"
        assert "Quarterly plan" in body_mp["attachment"]["preview"]

        # 3. Listing returns both attachments for sess_alpha and isolates sess_beta
        resp_list = await client.get("/v1/sessions/sess_alpha/attachments", headers=headers)
        assert resp_list.status == 200
        listed = await resp_list.json()
        assert listed["ok"] is True
        filenames = {item["filename"] for item in listed["attachments"]}
        assert filenames == {"notes.md", "plan.docx"}

        resp_other = await client.get("/v1/sessions/sess_beta/attachments", headers=headers)
        assert resp_other.status == 200
        assert (await resp_other.json())["attachments"] == []
