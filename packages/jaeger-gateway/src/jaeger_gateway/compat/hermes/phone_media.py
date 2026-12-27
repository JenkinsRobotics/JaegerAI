"""Normalize phone media for canonical chat submissions."""


def _normalize_phone_media(params: dict) -> tuple[list[str], list[dict]]:
    """Normalize iOS/Hermes `images`, `hosted_images`, and `attachments` into canonical fields."""
    images: list[str] = []
    attachments: list[dict] = []

    def _add_image_item(item) -> None:
        if isinstance(item, str) and item.strip():
            images.append(item.strip())
        elif isinstance(item, dict):
            raw_b64 = item.get("data_base64") or item.get("base64") or item.get("data") or item.get("url")
            if isinstance(raw_b64, str) and raw_b64.strip():
                images.append(raw_b64.strip())
            elif isinstance(item.get("attachment_id") or item.get("id"), str):
                att_id = str(item.get("attachment_id") or item.get("id")).strip()
                if att_id:
                    attachments.append({"name": att_id, "mime_type": str(item.get("mime_type") or item.get("mime") or "image/png"), "path": f"attachment_id:{att_id}"})

    for key in ("images", "hosted_images"):
        raw = params.get(key)
        if isinstance(raw, list):
            for entry in raw[:8]:
                _add_image_item(entry)

    raw_atts = params.get("attachments")
    if isinstance(raw_atts, list):
        for idx, att in enumerate(raw_atts[:8]):
            if not isinstance(att, dict):
                continue
            name = str(att.get("name") or att.get("filename") or f"attachment_{idx + 1}").strip()
            mime = str(att.get("mime_type") or att.get("mime") or "application/octet-stream").strip()
            b64 = att.get("data_base64") or att.get("base64") or att.get("data")
            path = att.get("path")
            att_id = att.get("attachment_id") or att.get("id")
            if isinstance(b64, str) and b64.strip() and mime.lower().startswith("image/"):
                images.append(b64.strip())
            elif isinstance(b64, str) and b64.strip():
                attachments.append({"name": name, "mime_type": mime, "data_base64": b64.strip()})
            elif isinstance(path, str) and path.strip():
                attachments.append({"name": name, "mime_type": mime, "path": path.strip()})
            elif isinstance(att_id, str) and att_id.strip():
                attachments.append({"name": name, "mime_type": mime, "path": f"attachment_id:{att_id.strip()}"})
    return images, attachments
