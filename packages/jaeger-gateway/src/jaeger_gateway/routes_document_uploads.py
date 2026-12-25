"""Authenticated session document attachment upload and listing routes."""

from __future__ import annotations

import asyncio
import base64
import binascii
from pathlib import Path
from typing import Any, Mapping

from aiohttp import web

from .routes_helpers import external_session_guard, has_owner_access
from .runtime_modules.document_upload_service import (
    DocumentUploadError,
    DocumentUploadService,
)

DOCUMENT_UPLOADS_KEY: Any = (
    web.AppKey("document_uploads", DocumentUploadService)
    if hasattr(web, "AppKey")
    else "document_uploads"
)


async def _read_multipart_upload(
    request: web.Request,
    *,
    max_file_bytes: int,
) -> tuple[str, bytes, str]:
    reader = await request.multipart()
    filename = ""
    content_type = ""
    chunks: list[bytes] = []
    total = 0
    found_file = False

    parts_seen = 0
    while True:
        part = await reader.next()
        if part is None:
            break
        parts_seen += 1
        if parts_seen > 16:
            raise DocumentUploadError("Too many multipart parts.", status=400, code="too_many_parts")
        if part.name == "filename" and not filename:
            raw_fn = await part.read_chunk(4096)
            extra = await part.read_chunk(1)
            if extra:
                raise DocumentUploadError("Filename field is too large.", status=400, code="filename_too_large")
            filename = raw_fn.decode("utf-8", errors="replace").strip()
            continue
        if part.name in {"file", "attachment"} or getattr(part, "filename", None):
            found_file = True
            if getattr(part, "filename", None):
                filename = str(part.filename)
            content_type = str(part.headers.get("Content-Type") or "")
            while True:
                chunk = await part.read_chunk(65_536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_file_bytes:
                    raise DocumentUploadError(
                        f"File exceeds maximum allowed size of {max_file_bytes} bytes.",
                        status=413,
                        code="file_too_large",
                    )
                chunks.append(chunk)
            break

    if not found_file:
        raise DocumentUploadError("Multipart request must include a 'file' part.", status=400, code="missing_file")
    return filename, b"".join(chunks), content_type


async def _read_json_upload(
    request: web.Request,
    *,
    max_file_bytes: int,
) -> tuple[str, bytes, str]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise DocumentUploadError("Invalid JSON body.", status=400, code="invalid_json") from exc
    if not isinstance(body, Mapping):
        raise DocumentUploadError("JSON object required.", status=400, code="invalid_json")

    filename = str(body.get("filename") or "").strip()
    content_type = str(body.get("content_type") or "").strip()
    b64_payload = body.get("content_base64")
    if b64_payload is None:
        b64_payload = body.get("data_base64")

    if isinstance(b64_payload, str):
        max_b64_len = ((max_file_bytes + 2) // 3) * 4 + 64
        if len(b64_payload) > max_b64_len:
            raise DocumentUploadError(
                f"File exceeds maximum allowed size of {max_file_bytes} bytes.",
                status=413,
                code="file_too_large",
            )
        try:
            raw = await asyncio.to_thread(base64.b64decode, b64_payload.encode("ascii"), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise DocumentUploadError("Invalid base64 payload.", status=400, code="invalid_base64") from exc
        return filename, raw, content_type

    text_payload = body.get("content")
    if isinstance(text_payload, str):
        raw_text = text_payload.encode("utf-8")
        if len(raw_text) > max_file_bytes:
            raise DocumentUploadError(
                f"File exceeds maximum allowed size of {max_file_bytes} bytes.",
                status=413,
                code="file_too_large",
            )
        return filename, raw_text, content_type or "text/plain"

    raise DocumentUploadError(
        "JSON upload must provide 'content_base64' (or 'content').",
        status=400,
        code="missing_content",
    )


def register_document_upload_routes(
    app: web.Application,
    *,
    store: Any,
    state_dir: Path,
    service: DocumentUploadService | None = None,
) -> DocumentUploadService:
    """Register authenticated ``POST/GET /v1/sessions/{session_id}/attachments`` routes."""
    owned = service is None
    active_service = service or DocumentUploadService(state_dir)
    app[DOCUMENT_UPLOADS_KEY] = active_service

    if owned:
        async def _close_uploads(_app: web.Application) -> None:
            active_service.close()

        app.on_cleanup.append(_close_uploads)

    async def post_attachment(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        sid = request.match_info["session_id"].strip()
        blocked = external_session_guard(store, request, sid)
        if blocked is not None:
            return blocked

        ctype = (request.content_type or "").lower()
        try:
            if ctype.startswith("multipart/"):
                filename, data, file_ctype = await _read_multipart_upload(
                    request,
                    max_file_bytes=active_service.max_file_bytes,
                )
            elif ctype == "application/json":
                filename, data, file_ctype = await _read_json_upload(
                    request,
                    max_file_bytes=active_service.max_file_bytes,
                )
            else:
                raise DocumentUploadError(
                    "Unsupported Content-Type; use 'application/json' or 'multipart/form-data'.",
                    status=415,
                    code="unsupported_content_type",
                )
            attachment = await asyncio.to_thread(
                active_service.upload,
                session_id=sid,
                filename=filename,
                data=data,
                content_type=file_ctype,
            )
        except DocumentUploadError as exc:
            return web.json_response({"ok": False, "error": str(exc), "code": exc.code}, status=exc.status)

        return web.json_response(
            {"ok": True, "attachment": attachment},
            status=201,
            headers={"Cache-Control": "no-store"},
        )

    async def get_attachments(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        sid = request.match_info["session_id"].strip()
        blocked = external_session_guard(store, request, sid)
        if blocked is not None:
            return blocked

        raw_limit = request.query.get("limit", "100")
        try:
            limit = max(1, min(500, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid limit parameter."}, status=400)

        items = await asyncio.to_thread(active_service.list_attachments, sid, limit=limit)
        return web.json_response(
            {"ok": True, "session_id": sid, "attachments": items},
            headers={"Cache-Control": "no-store"},
        )

    async def get_attachment_detail(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        sid = request.match_info["session_id"].strip()
        aid = request.match_info["attachment_id"].strip()
        if not sid or not aid:
            return web.json_response({"ok": False, "error": "Session and attachment IDs required."}, status=400)
        blocked = external_session_guard(store, request, sid)
        if blocked is not None:
            return blocked
        item = await asyncio.to_thread(active_service.get_attachment, aid, session_id=sid)
        if item is None:
            return web.json_response({"ok": False, "error": "Attachment not found."}, status=404)
        return web.json_response({"ok": True, "attachment": item}, headers={"Cache-Control": "no-store"})

    app.router.add_post("/v1/sessions/{session_id}/attachments", post_attachment)
    app.router.add_get("/v1/sessions/{session_id}/attachments", get_attachments)
    app.router.add_get("/v1/sessions/{session_id}/attachments/{attachment_id}", get_attachment_detail)
    return active_service


__all__ = ["DOCUMENT_UPLOADS_KEY", "register_document_upload_routes"]
