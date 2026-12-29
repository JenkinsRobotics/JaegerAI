"""People identification/enrollment, OS1 operator calibration, and Watch-Along media recall."""

from __future__ import annotations

from collections import Counter
import math
import re
import time
from typing import Any, Mapping

from ..routes_perception_controls import policy_capture_enabled
from .vision_camera_service import capture_fresh_droid_jpeg
import logging

logger = logging.getLogger(__name__)


def on_media_playback_segment(rt: Any, seg: Any) -> None:
    """Persist passive media-playback transcript into WorldModel without triggering replies."""
    try:
        rt.world.record_perception(
            modality="audiovisual",
            kind="watch_media",
            payload={
                "source": getattr(seg, "source", "media_playback").value
                if hasattr(getattr(seg, "source", None), "value")
                else "media_playback",
                "offset_s": getattr(seg, "stream_offset_s", None),
                "started_at": getattr(seg, "started_at", time.time()),
                "ended_at": getattr(seg, "ended_at", time.time()),
                "app_bundle": getattr(seg, "app_bundle", ""),
                "transcript": str(getattr(seg, "text", ""))[:1600],
            },
            salience=0.45,
            max_retained=2000,
        )
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)


def watch_along_status(rt: Any) -> dict[str, Any]:
    snap = rt.audio_streams.snapshot()
    persisted = len(rt.world.recent_perceptions(limit=2000, modality="audiovisual"))
    return {
        "audio_streams": snap,
        "world_audiovisual_count": persisted,
    }


def watch_ingest_media(rt: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    text = str(body.get("text") or body.get("transcript") or "").strip()
    offset_raw = body.get("offset_s")
    offset_s = float(offset_raw) if offset_raw is not None else None
    scene = str(body.get("scene") or body.get("summary") or "").strip()
    app_bundle = str(body.get("app_bundle") or "").strip()
    seg = rt.audio_streams.ingest_media(
        text or scene,
        started_at=float(body["started_at"]) if body.get("started_at") is not None else None,
        ended_at=float(body["ended_at"]) if body.get("ended_at") is not None else None,
        stream_offset_s=offset_s,
        app_bundle=app_bundle,
    )
    if scene and text:
        rt.world.record_perception(
            modality="audiovisual",
            kind="watch_scene",
            payload={
                "source": "media_scene",
                "offset_s": offset_s,
                "summary": scene[:1600],
                "transcript": text[:1600],
                "app_bundle": app_bundle,
            },
            salience=0.55,
            max_retained=2000,
        )
    return {
        "ok": True,
        "ingested": seg is not None,
        "status": watch_along_status(rt),
    }


def watch_room_check(rt: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    text = str(body.get("text") or "").strip()
    if not text and body.get("assistant_playback"):
        rt._watch_own_voice.record_assistant_speech(str(body["assistant_playback"])[:4000])
        return {"ok": True, "recorded": True}
    echo = rt._watch_own_voice.check_candidate(text)
    if echo.is_own_voice:
        return {"ok": True, "accepted": False, "source": "assistant_playback",
                "reason": "own_voice_filtered", "overlap_ratio": echo.similarity}
    dec = rt.audio_streams.evaluate_room_mic(text)
    return {
        "ok": True,
        "accepted": dec.accepted,
        "source": dec.source.value,
        "reason": dec.reason,
        "overlap_ratio": dec.overlap_ratio,
        "matched_media_text": dec.matched_media_text,
    }


def watch_along_recall(rt: Any, question: str, *, top_k: int = 8) -> dict[str, Any]:
    """Retrieve IDF-ranked early-clue and recent audiovisual evidence across the full session."""
    from jaeger_droid.audio_streams import _token_set

    k = max(4, min(12, int(top_k)))
    in_mem = rt.audio_streams.retrieve_evidence(question, recent_k=2, top_k=k)
    persisted = rt.world.recent_perceptions(limit=1200, modality="audiovisual")
    q_terms = _token_set(question, drop_stopwords=True)

    world_docs: list[tuple[Any, dict[str, Any], set[str]]] = []
    df: Counter[str] = Counter()
    for ev in persisted:
        p = ev.payload if isinstance(ev.payload, dict) else {}
        blob = f"{p.get('summary', '')} {p.get('transcript', '')} {p.get('label', '')}".strip()
        if not blob:
            continue
        toks = _token_set(blob, drop_stopwords=True)
        world_docs.append((ev, p, toks))
        for t in toks:
            df[t] += 1

    n_docs = max(1, len(world_docs))
    world_scored: list[tuple[float, float, dict[str, Any]]] = []
    for ev, p, b_terms in world_docs:
        hits = q_terms & b_terms
        if not hits:
            continue
        score = sum(math.log((n_docs + 1.0) / (df[t] + 1.0)) + 1.0 for t in hits)
        world_scored.append((score, float(ev.timestamp), {
            "source": str(p.get("source") or ev.kind),
            "offset_s": p.get("offset_s"),
            "timestamp": round(float(ev.timestamp), 2),
            "summary": str(p.get("summary") or "")[:400],
            "transcript": str(p.get("transcript") or p.get("label") or "")[:500],
        }))
    world_scored.sort(key=lambda row: (row[0], -row[1]), reverse=True)
    top_world = [row[2] for row in world_scored[:k]]

    seen_keys: set[tuple[Any, str]] = set()
    merged: list[dict[str, Any]] = []
    for item in in_mem + top_world:
        txt = str(item.get("text") or item.get("transcript") or item.get("summary") or "")
        key = (item.get("offset_s"), txt[:80])
        if key not in seen_keys:
            seen_keys.add(key)
            merged.append(item)
        if len(merged) >= k + 2:
            break
    merged.sort(key=lambda r: (float(r["offset_s"]) if r.get("offset_s") is not None else float(r.get("timestamp") or r.get("started_at") or 0.0)))
    return {
        "question": question,
        "total_media_buffered": rt.audio_streams.snapshot()["media_segments_buffered"],
        "total_world_events": len(persisted),
        "evidence": merged,
    }


def identify_room_people(rt: Any, *, center_on_primary: bool = False) -> dict[str, Any]:
    if not policy_capture_enabled(getattr(rt, "state_dir", None), "camera"):
        return {"ok": False, "error": "camera_disabled", "total_faces": 0, "faces": []}
    if rt.governor.snapshot().get("estop_active"):
        return {"ok": False, "error": "estop_active", "total_faces": 0, "faces": []}
    try:
        jpeg = capture_fresh_droid_jpeg(rt, summary="people_scan")
    except Exception as exc:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        return {"ok": False, "error": str(exc), "total_faces": 0, "faces": [], "known_people": rt.people.list_people()}
    scan = rt.people.detect_and_identify(jpeg)
    if center_on_primary and scan.primary_offset is not None:
        dx, dy = scan.primary_offset
        try:
            if abs(dx) >= 0.08 or abs(dy) >= 0.08:
                pose = rt.droid.status().get("pose") or {}
                cur_pan = float(pose.get("pan_deg") or 0.0)
                cur_tilt = float(pose.get("tilt_deg") or 0.0)
                rt.droid.act(
                    "look_at",
                    {
                        "pan_deg": max(-145.0, min(145.0, round(cur_pan - dx * 28.0, 1))),
                        "tilt_deg": max(-60.0, min(60.0, round(cur_tilt - dy * 20.0, 1))),
                    },
                )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return {
        "ok": not bool(scan.error),
        **scan.to_dict(),
        "remembered_total": len(rt.people.list_people()),
    }


def remember_person(
    rt: Any,
    *,
    name: str,
    role: str = "friend",
    notes: str = "",
    position: str = "auto",
    face_slot: int | None = None,
    enroll_camera: bool = True,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "name_required"}
    clean_role = (role or "friend").strip().lower() or "friend"
    if enroll_camera and not policy_capture_enabled(getattr(rt, "state_dir", None), "camera"):
        return {"ok": False, "error": "camera_disabled"}
    res: dict[str, Any]
    if enroll_camera and not rt.governor.snapshot().get("estop_active"):
        try:
            jpeg = capture_fresh_droid_jpeg(rt, summary=f"enroll_face:{clean_name}")
            res = rt.people.enroll_face_from_frame(
                jpeg,
                name=clean_name,
                role=clean_role,
                notes=notes,
                position=position,
                face_slot=face_slot,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            prof = rt.people.register_person_profile(name=clean_name, role=clean_role, notes=notes)
            res = {**prof, "camera_warning": str(exc)}
    else:
        res = rt.people.register_person_profile(name=clean_name, role=clean_role, notes=notes)

    if res.get("ok"):
        if clean_role == "owner":
            rt.identity.update(owner_name=clean_name)
        try:
            note_part = f" — {notes.strip()}" if notes.strip() else ""
            slug = re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_") or "person"
            rt.memory.remember(
                f"person_{slug}",
                f"Person known to Jaeger: {clean_name} (role: {clean_role}){note_part}",
                subject="owner",
                category="people",
            )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return res


def get_operator_calibration(rt: Any) -> dict[str, Any]:
    prof = rt.identity.get()
    return {
        "ok": True,
        "ai_name": prof.ai_name,
        "unit_id": prof.unit_id,
        "owner_name": prof.owner_name,
        "voice_engine": prof.voice_engine,
        "voice_id": prof.voice_id,
        "personality": prof.personality,
        "mission": prof.mission,
        "calibration": dict(prof.calibration or {}),
        "calibrated": bool((prof.calibration or {}).get("completed_at")),
        "people": rt.people.list_people(),
    }


def save_operator_calibration(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    prof = rt.identity.get()
    cal = dict(prof.calibration or {})
    for k in (
        "architecture_mode",
        "social_style",
        "candor",
        "autonomy_posture",
        "voice_preference",
        "bond_notes",
    ):
        if payload.get(k) is not None and str(payload.get(k)).strip():
            cal[k] = str(payload.get(k)).strip()
    cal["completed_at"] = time.time()

    updates: dict[str, Any] = {"calibration": cal}
    owner_name = str(payload.get("owner_name") or "").strip()
    if owner_name:
        updates["owner_name"] = owner_name
    if "ai_name" in payload and payload.get("ai_name") is not None:
        updates["ai_name"] = str(payload.get("ai_name") or "").strip()
    if "unit_id" in payload and payload.get("unit_id") is not None:
        updates["unit_id"] = str(payload.get("unit_id") or "").strip()
    voice_engine = str(payload.get("voice_engine") or "").strip()
    if voice_engine:
        updates["voice_engine"] = voice_engine
    voice_id = str(payload.get("voice_id") or "").strip()
    if voice_id:
        updates["voice_id"] = voice_id

    explicit_p = str(payload.get("personality") or "").strip()
    if explicit_p:
        updates["personality"] = explicit_p
    else:
        bits = [
            f"Architecture: {cal['architecture_mode']}" if cal.get("architecture_mode") else "",
            f"Social vibe: {cal['social_style']}" if cal.get("social_style") else "",
            f"Candor: {cal['candor']}" if cal.get("candor") else "",
            f"Autonomy: {cal['autonomy_posture']}" if cal.get("autonomy_posture") else "",
        ]
        joined = "; ".join(b for b in bits if b)
        if joined:
            updates["personality"] = f"Present, grounded, human-sounding companion. {joined}."

    updated = rt.identity.update(**updates)
    if owner_name:
        try:
            remember_person(
                rt,
                name=owner_name,
                role="owner",
                notes=cal.get("bond_notes") or "Primary human operator registered via OS1 calibration",
                enroll_camera=not bool(rt.droid.status().get("sleeping", True)),
            )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    try:
        rt.memory.remember(
            "os1_operator_calibration",
            f"Operator OS1 calibration saved for {updated.owner_name}: {updated.personality}",
            subject="owner",
            category="preference",
        )
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return {
        "ok": True,
        "identity": updated.to_dict(),
        "calibration": dict(updated.calibration or {}),
    }
