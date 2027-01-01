"""Hybrid YouTube Multimodal Research, Playlist Ingestion & Production Style-DNA Library.

Supports BOTH:
  1. Built-in YouTube Data API v3 (`<state_dir>/secrets/youtube_api_key`): fast search,
     statistics, full playlist enumeration, and channel metadata.
  2. 3rd-party / zero-API fallbacks (`yt-dlp`, `ffmpeg`/`ffprobe`, `whisper-cli`, and local
     joint audiovisual multimodal video+audio inference @ 4 FPS): works even without API
     quota, retrieves bounded video clips into `<state_dir>/video-intake/`, measures real
     shot/scene-cut pacing via `ffmpeg`, extracts captions/transcripts, and watches actual
     moving video + synchronized audio (not just still images!).

Stores ingested videos, playlists, and synthesized Style DNA in embedded SQLite WAL
(`<state_dir>/youtube_references.sqlite3`) and also indexes existing saved research packs
under `<state_dir>/research/youtube/` so agents can produce content matching the exact
reference videos and playlists the owner saves.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Callable, Mapping

from .av_analysis import analyze_video, watch_recorded_video
from .data_api import _read_key, _request, search_public_videos

import logging
logger = logging.getLogger(__name__)

__all__ = [
    "YouTubeReferenceLibrary",
    "extract_playlist_id",
    "extract_video_id",
    "fetch_playlist_items",
    "fetch_video_captions",
    "measure_scene_pacing",
    "retrieve_video_to_intake",
    "search_videos_hybrid",
    "synthesize_style_brief",
]

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_VIDEO_URL_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_PLAYLIST_ID_RE = re.compile(r"(?:PL|UU|OLAK5uy_|RD|LL)[A-Za-z0-9_-]{8,80}")
_PLAYLIST_URL_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]{10,90})")
_VTT_TS_RE = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3}\s+-->\s+\d{2}:\d{2}:\d{2}\.\d{3}")
_TAG_RE = re.compile(r"<[^>]+>")


def extract_video_id(raw: str) -> str:
    """Extract an 11-character YouTube video ID from a raw ID or watch/shorts/youtu.be URL."""
    s = (raw or "").strip()
    if _VIDEO_ID_RE.fullmatch(s):
        return s
    m = _VIDEO_URL_RE.search(s)
    return m.group(1) if m else ""


def extract_playlist_id(raw: str) -> str:
    """Extract a YouTube playlist ID from a URL or raw ID."""
    s = (raw or "").strip()
    m = _PLAYLIST_URL_RE.search(s)
    if m:
        return m.group(1)
    if _PLAYLIST_ID_RE.fullmatch(s):
        return s
    return ""


def _resolve_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        cand = Path(prefix) / name
        if cand.is_file():
            return str(cand)
    return name


def _run_cmd(args: list[str], *, stage: str, timeout: int = 30) -> str:
    resolved = [_resolve_bin(args[0]), *args[1:]]
    try:
        proc = subprocess.run(resolved, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        raise RuntimeError(f"{stage}: executable {args[0]!r} is not installed.") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{stage}: timed out after {timeout}s.") from None
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        http = re.search(r"HTTP Error (\d{3})", err)
        detail = f"HTTP {http.group(1)}" if http else (err.splitlines()[-1][:220] if err else f"exit {proc.returncode}")
        raise RuntimeError(f"{stage}: {detail}")
    return proc.stdout


def search_videos_hybrid(state_dir: Path, query: str, *, limit: int = 8) -> dict[str, Any]:
    """Search YouTube via official Data API v3 first, falling back seamlessly to 3rd-party yt-dlp."""
    q = (query or "").strip()
    if not q or len(q) > 250:
        raise ValueError("YouTube search query must be 1-250 characters.")
    lim = max(1, min(int(limit or 8), 10))
    api_err = ""
    try:
        res = search_public_videos(state_dir, q, limit=lim)
        res["backend"] = "youtube_data_api_v3"
        return res
    except Exception as exc:  # noqa: BLE001 — fall through to 3rd-party yt-dlp
        logger.debug("search_videos_hybrid: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        api_err = str(exc)

    raw = _run_cmd(
        [
            "yt-dlp",
            "--ignore-config",
            "--flat-playlist",
            "--dump-single-json",
            "--no-warnings",
            "--socket-timeout",
            "10",
            f"ytsearch{lim}:{q}",
        ],
        stage="yt-dlp YouTube search",
        timeout=25,
    )
    data = json.loads(raw or "{}")
    videos: list[dict[str, Any]] = []
    for entry in (data.get("entries") or [])[:lim]:
        if not isinstance(entry, Mapping):
            continue
        vid = extract_video_id(str(entry.get("id") or entry.get("url") or ""))
        if not vid:
            continue
        videos.append({
            "video_id": vid,
            "title": str(entry.get("title") or "").strip(),
            "channel": str(entry.get("channel") or entry.get("uploader") or "").strip(),
            "channel_id": str(entry.get("channel_id") or "").strip(),
            "duration_s": entry.get("duration"),
            "view_count": entry.get("view_count"),
            "description": str(entry.get("description") or "")[:500],
            "url": f"https://www.youtube.com/watch?v={vid}",
        })
    return {
        "provider": "yt-dlp (3rd-party fallback)",
        "backend": "yt_dlp",
        "api_fallback_reason": api_err,
        "videos": videos,
    }


def _resolve_saved_playlist_by_name(state_dir: Path, name: str) -> tuple[str, dict[str, Any] | None]:
    """Match a playlist title against existing `<state_dir>/research/youtube/*/job.json` folders."""
    research_root = state_dir / "research" / "youtube"
    if not research_root.is_dir():
        return "", None
    low = (name or "").strip().casefold()
    for job_file in sorted(research_root.glob("*/job.json")):
        try:
            rec = json.loads(job_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.debug("_resolve_saved_playlist_by_name: suppressed %s: %s", type(exc).__name__, exc)
            continue
        if not isinstance(rec, dict):
            continue
        title = str(rec.get("playlist_title") or "").strip()
        pid = str(rec.get("playlist_id") or "").strip()
        if pid and (title.casefold() == low or pid.casefold() == low or low in title.casefold()):
            return pid, rec
    return "", None


def fetch_playlist_items(state_dir: Path, playlist: str, *, limit: int = 25) -> dict[str, Any]:
    """List videos in a YouTube playlist using Data API v3, 3rd-party yt-dlp, or saved local research state."""
    raw = (playlist or "").strip()
    if not raw:
        raise ValueError("Provide a YouTube playlist URL, playlist ID, or saved playlist name.")
    lim = max(1, min(int(limit or 25), 100))
    saved_rec: dict[str, Any] | None = None
    pid = extract_playlist_id(raw)
    if not pid:
        pid, saved_rec = _resolve_saved_playlist_by_name(state_dir, raw)
    else:
        _, saved_rec = _resolve_saved_playlist_by_name(state_dir, pid)

    api_err = ""
    if pid:
        # 1. Built-in YouTube Data API v3
        try:
            key = _read_key(state_dir)
            meta = _request("playlists", key, part="snippet,contentDetails", id=pid)
            pl_item = (meta.get("items") or [{}])[0]
            pl_title = str(((pl_item.get("snippet") or {}).get("title")) or (saved_rec or {}).get("playlist_title") or pid)
            pl_channel = str(((pl_item.get("snippet") or {}).get("channelTitle")) or "")
            items_out: list[dict[str, Any]] = []
            token = ""
            while len(items_out) < lim:
                params: dict[str, Any] = {
                    "part": "snippet,contentDetails",
                    "playlistId": pid,
                    "maxResults": min(50, lim - len(items_out)),
                }
                if token:
                    params["pageToken"] = token
                page = _request("playlistItems", key, **params)
                for row in page.get("items") or []:
                    sn = row.get("snippet") or {}
                    vid = str((sn.get("resourceId") or {}).get("videoId") or "").strip()
                    if not _VIDEO_ID_RE.fullmatch(vid):
                        continue
                    items_out.append({
                        "video_id": vid,
                        "title": str(sn.get("title") or "").strip(),
                        "channel": str(sn.get("videoOwnerChannelTitle") or sn.get("channelTitle") or "").strip(),
                        "added_at": str(sn.get("publishedAt") or ""),
                        "position": sn.get("position"),
                        "description": str(sn.get("description") or "")[:400],
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    })
                token = str(page.get("nextPageToken") or "")
                if not token:
                    break
            return {
                "ok": True,
                "backend": "youtube_data_api_v3",
                "playlist_id": pid,
                "playlist_title": pl_title,
                "channel": pl_channel,
                "count": len(items_out),
                "videos": items_out[:lim],
                "url": f"https://www.youtube.com/playlist?list={pid}",
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("fetch_playlist_items: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            api_err = str(exc)

        # 2. 3rd-party yt-dlp playlist extraction (zero API quota required)
        try:
            pl_url = raw if raw.startswith("http") else f"https://www.youtube.com/playlist?list={pid}"
            raw_json = _run_cmd(
                [
                    "yt-dlp",
                    "--ignore-config",
                    "--flat-playlist",
                    "--playlist-end",
                    str(lim),
                    "--dump-single-json",
                    "--no-warnings",
                    "--socket-timeout",
                    "10",
                    pl_url,
                ],
                stage="yt-dlp playlist fetch",
                timeout=35,
            )
            data = json.loads(raw_json or "{}")
            items_out = []
            for idx, entry in enumerate((data.get("entries") or [])[:lim]):
                if not isinstance(entry, Mapping):
                    continue
                vid = extract_video_id(str(entry.get("id") or entry.get("url") or ""))
                if not vid:
                    continue
                items_out.append({
                    "video_id": vid,
                    "title": str(entry.get("title") or "").strip(),
                    "channel": str(entry.get("channel") or entry.get("uploader") or "").strip(),
                    "duration_s": entry.get("duration"),
                    "view_count": entry.get("view_count"),
                    "position": idx,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
            return {
                "ok": True,
                "backend": "yt_dlp",
                "api_fallback_reason": api_err,
                "playlist_id": pid,
                "playlist_title": str(data.get("title") or (saved_rec or {}).get("playlist_title") or pid),
                "channel": str(data.get("channel") or data.get("uploader") or ""),
                "count": len(items_out),
                "videos": items_out,
                "url": f"https://www.youtube.com/playlist?list={pid}",
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("fetch_playlist_items: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            api_err = f"{api_err}; yt-dlp: {exc}" if api_err else str(exc)

    # 3. Local saved research state fallback (e.g. ~/.jaeger/research/youtube/yt_*)
    if saved_rec is not None:
        vids = []
        for v in (saved_rec.get("videos") or [])[:lim]:
            if not isinstance(v, Mapping):
                continue
            vid = extract_video_id(str(v.get("id") or v.get("url") or ""))
            if not vid:
                continue
            vids.append({
                "video_id": vid,
                "title": str(v.get("title") or "").strip(),
                "channel": str(v.get("channel") or "").strip(),
                "duration_s": v.get("duration"),
                "position": v.get("position"),
                "url": f"https://www.youtube.com/watch?v={vid}",
            })
        return {
            "ok": True,
            "backend": "local_research_cache",
            "api_fallback_reason": api_err,
            "playlist_id": str(saved_rec.get("playlist_id") or pid),
            "playlist_title": str(saved_rec.get("playlist_title") or raw),
            "channel": str(saved_rec.get("channel") or ""),
            "count": len(vids),
            "videos": vids,
            "url": str(saved_rec.get("playlist_url") or ""),
        }

    raise RuntimeError(f"Could not resolve YouTube playlist {raw!r}: {api_err or 'not found'}")


def _clean_vtt(raw_vtt: str) -> str:
    lines: list[str] = []
    seen_last = ""
    for line in (raw_vtt or "").splitlines():
        s = line.strip()
        if not s or s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:") or _VTT_TS_RE.match(s):
            continue
        if s.isdigit():
            continue
        cleaned = _TAG_RE.sub("", s).replace("&nbsp;", " ").strip()
        if not cleaned or cleaned == seen_last:
            continue
        seen_last = cleaned
        lines.append(cleaned)
    return " ".join(lines)


def fetch_video_captions(video_id: str, *, timeout: int = 20) -> dict[str, Any]:
    """Retrieve official or auto-generated English captions via yt-dlp without downloading video bytes."""
    vid = extract_video_id(video_id)
    if not vid:
        raise ValueError("Invalid YouTube video ID or URL.")
    with tempfile.TemporaryDirectory(prefix="jaeger-yt-subs-") as td:
        tmp = Path(td)
        try:
            info_raw = _run_cmd(
                [
                    "yt-dlp",
                    "--ignore-config",
                    "--no-playlist",
                    "--skip-download",
                    "--write-subs",
                    "--write-auto-subs",
                    "--sub-langs",
                    "en.*,en",
                    "--sub-format",
                    "vtt",
                    "--print-json",
                    "--no-warnings",
                    "--socket-timeout",
                    "10",
                    "-o",
                    str(tmp / "cap.%(ext)s"),
                    f"https://www.youtube.com/watch?v={vid}",
                ],
                stage="YouTube caption retrieval",
                timeout=timeout,
            )
        except RuntimeError as exc:
            return {"ok": False, "video_id": vid, "transcript": "", "error": str(exc)}
        meta: dict[str, Any] = {}
        for ln in reversed(info_raw.splitlines()):
            if ln.strip().startswith("{"):
                try:
                    meta = json.loads(ln)
                    break
                except ValueError as exc:
                    logger.debug("fetch_video_captions: suppressed %s: %s", type(exc).__name__, exc)
        vtts = sorted(tmp.glob("*.vtt"))
        transcript = _clean_vtt(vtts[0].read_text(encoding="utf-8", errors="replace")) if vtts else ""
        return {
            "ok": bool(transcript),
            "video_id": vid,
            "title": str(meta.get("title") or "").strip(),
            "channel": str(meta.get("channel") or meta.get("uploader") or "").strip(),
            "duration_s": meta.get("duration"),
            "view_count": meta.get("view_count"),
            "description": str(meta.get("description") or "")[:800],
            "tags": list(meta.get("tags") or [])[:15],
            "transcript": transcript[:16_000],
            "transcript_chars": len(transcript),
            "source": "yt_dlp_captions" if transcript else "none",
        }


def retrieve_video_to_intake(state_dir: Path, video_id: str, *, max_height: int = 480) -> Path:
    """Ensure a bounded playable copy of ``video_id`` exists under ``<state_dir>/video-intake/``.

    Reuses an existing `.webm` or `.mp4` capture if already present, otherwise fetches a bounded
    <=480p / <=120MB copy via 3rd-party `yt-dlp` so `watch_recorded_video` (local multimodal moving
    video + raw audio) and `measure_scene_pacing` work automatically on any public YouTube video.
    """
    vid = extract_video_id(video_id)
    if not vid:
        raise ValueError("Invalid YouTube video ID or URL.")
    intake = (state_dir / "video-intake").resolve()
    intake.mkdir(parents=True, exist_ok=True)
    for ext in (".webm", ".mp4", ".mkv"):
        existing = (intake / f"{vid}{ext}").resolve()
        if existing.is_file() and intake in existing.parents and existing.stat().st_size > 1024:
            return existing
    _run_cmd(
        [
            "yt-dlp",
            "--ignore-config",
            "--no-playlist",
            "--no-progress",
            "--no-warnings",
            "--socket-timeout",
            "10",
            "--retries",
            "1",
            "--max-filesize",
            "120M",
            "-f",
            f"b[height<={int(max_height)}]/bv[height<={int(max_height)}]+ba/b",
            "--merge-output-format",
            "mp4",
            "-o",
            str(intake / f"{vid}.%(ext)s"),
            f"https://www.youtube.com/watch?v={vid}",
        ],
        stage="YouTube video intake retrieval",
        timeout=60,
    )
    for ext in (".mp4", ".webm", ".mkv"):
        cand = (intake / f"{vid}{ext}").resolve()
        if cand.is_file() and intake in cand.parents:
            return cand
    raise RuntimeError(f"YouTube intake retrieval produced no playable media file for {vid}.")


def measure_scene_pacing(
    source: Path, *, sample_seconds: float = 120.0, threshold: float = 0.30,
    start_seconds: float = 0.0, measure_silence: bool = False,
) -> dict[str, Any]:
    """Measure true temporal editing cadence (scene cuts, cuts/min, avg shot length) via ffmpeg."""
    if not source.is_file():
        return {"ok": False, "error": "video file not found"}
    dur_raw = _run_cmd(
        [
            "ffprobe",
            "-protocol_whitelist", "file",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(source),
        ],
        stage="Video duration probe",
        timeout=12,
    ).strip()
    total_dur = float(dur_raw)
    if not 0 <= start_seconds < total_dur < float("inf") or not 0 < sample_seconds < float("inf"):
        raise ValueError("Invalid scene analysis window.")
    window = min(total_dur - start_seconds, float(sample_seconds))
    cmd = [
        _resolve_bin("ffmpeg"),
        "-nostdin",
        "-hide_banner",
        "-protocol_whitelist", "file",
        "-ss", str(start_seconds),
        "-t", str(window),
        "-i",
        str(source),
        *(["-map", "0:v:0", "-map", "0:a:0", "-af", "silencedetect=n=-40dB:d=0.15"]
          if measure_silence else ["-an"]),
        "-vf",
        f"select='gt(scene,{threshold})',showinfo",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "duration_s": round(total_dur, 3), "error": str(exc)}
    if proc.returncode:
        return {"ok": False, "error": "FFmpeg could not measure scene cuts."}
    log = proc.stderr or ""
    cuts = [
        round(float(m[1]), 2) for m in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", log)
        if float(m[1]) < window
    ]
    quiet = []
    if measure_silence:
        for a, b in re.findall(r"silence_start: ([0-9.]+).*?silence_end: ([0-9.]+)", log, re.DOTALL):
            if float(a) < window:
                quiet.append([round(float(a), 3), round(min(float(b), window), 3)])
    cuts_per_min = round((len(cuts) / window) * 60.0, 2)
    avg_shot_s = round(window / max(1, len(cuts) + 1), 2)
    pacing_label = (
        "hyper_fast_shortform" if cuts_per_min >= 20
        else "fast_youtube" if cuts_per_min >= 10
        else "moderate_narrative" if cuts_per_min >= 4
        else "slow_cinematic"
    )
    return {
        "ok": True,
        "duration_s": round(total_dur, 3),
        "analyzed_window_s": round(window, 3),
        "scene_cut_count": len(cuts),
        "cuts_per_minute": cuts_per_min,
        "avg_shot_seconds": avg_shot_s,
        "pacing_style": pacing_label,
        "sample_cut_timestamps_s": cuts[:25],
        **({"quiet_intervals_s": quiet[:40]} if measure_silence else {}),
    }


def synthesize_style_brief(references: Sequence[Mapping[str, Any]], *, topic: str = "") -> dict[str, Any]:
    """Distill a structured production Style DNA brief from ingested reference videos/playlists."""
    if not references:
        return {
            "ok": False,
            "error": "No reference videos ingested yet. Watch or ingest a video/playlist first.",
            "reference_count": 0,
        }
    cuts_rates = [float(r["pacing"]["cuts_per_minute"]) for r in references if isinstance(r.get("pacing"), Mapping) and r["pacing"].get("cuts_per_minute") is not None]
    shot_lens = [float(r["pacing"]["avg_shot_seconds"]) for r in references if isinstance(r.get("pacing"), Mapping) and r["pacing"].get("avg_shot_seconds") is not None]
    wpm_vals: list[float] = []
    hook_samples: list[str] = []
    visual_notes: list[str] = []
    channels: list[str] = []
    titles: list[str] = []
    for ref in references:
        if ref.get("title"):
            titles.append(str(ref["title"]))
        if ref.get("channel") and str(ref["channel"]) not in channels:
            channels.append(str(ref["channel"]))
        tr = str(ref.get("transcript") or "").strip()
        dur = float(ref.get("duration_s") or 0.0)
        if tr:
            words = tr.split()
            hook_samples.append(" ".join(words[:30]))
            if dur >= 15.0:
                wpm_vals.append(round((len(words) / dur) * 60.0, 1))
        av = str(ref.get("av_observations") or "").strip()
        if av:
            visual_notes.append(f"[{ref.get('title') or ref.get('video_id')}] {av[:360]}")

    avg_cpm = round(sum(cuts_rates) / len(cuts_rates), 1) if cuts_rates else None
    avg_shot = round(sum(shot_lens) / len(shot_lens), 2) if shot_lens else None
    avg_wpm = round(sum(wpm_vals) / len(wpm_vals), 1) if wpm_vals else None
    pacing_directive = (
        f"Target ~{avg_shot}s average shot duration (~{avg_cpm} cuts/min)"
        if avg_shot is not None and avg_cpm is not None
        else "Match reference visual cadence with crisp hook cuts in the first 5 seconds"
    )
    speech_directive = (
        f"Target ~{avg_wpm} words/min spoken cadence"
        if avg_wpm is not None
        else "Keep narration tight, conversational, and front-loaded with a visual hook"
    )
    return {
        "ok": True,
        "topic": topic,
        "reference_count": len(references),
        "reference_titles": titles[:15],
        "reference_channels": channels[:10],
        "metrics": {
            "avg_cuts_per_minute": avg_cpm,
            "avg_shot_seconds": avg_shot,
            "avg_spoken_wpm": avg_wpm,
        },
        "production_directives": [
            pacing_directive,
            speech_directive,
            "Match observed camera framing, lighting contrast, and sound-to-cut timing from the audiovisual timelines below.",
            "Keep original voice and scripts authentic; match structure, rhythm, and visual craft rather than copying lines.",
        ],
        "hook_examples": hook_samples[:6],
        "audiovisual_evidence": visual_notes[:6],
    }


class YouTubeReferenceLibrary:
    """Embedded SQLite WAL library of watched YouTube reference videos, playlists, and Style DNA."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "youtube_references.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS youtube_references (
                    video_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    channel TEXT NOT NULL DEFAULT '',
                    playlist_id TEXT NOT NULL DEFAULT '',
                    playlist_title TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    duration_s REAL NOT NULL DEFAULT 0.0,
                    view_count INTEGER,
                    transcript TEXT NOT NULL DEFAULT '',
                    av_observations TEXT NOT NULL DEFAULT '',
                    pacing_json TEXT NOT NULL DEFAULT '{}',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    style_notes TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_yt_ref_playlist
                    ON youtube_references(playlist_id, updated_at DESC);
                """
            )

    def upsert(self, record: Mapping[str, Any]) -> dict[str, Any]:
        vid = extract_video_id(str(record.get("video_id") or record.get("url") or ""))
        if not vid:
            raise ValueError("video_id is required")
        now = time.time()
        existing = self.get(vid) or {}
        merged = {
            "video_id": vid,
            "title": str(record.get("title") or existing.get("title") or "").strip(),
            "channel": str(record.get("channel") or existing.get("channel") or "").strip(),
            "playlist_id": str(record.get("playlist_id") or existing.get("playlist_id") or "").strip(),
            "playlist_title": str(record.get("playlist_title") or existing.get("playlist_title") or "").strip(),
            "url": str(record.get("url") or existing.get("url") or f"https://www.youtube.com/watch?v={vid}"),
            "duration_s": float(record.get("duration_s") or existing.get("duration_s") or 0.0),
            "view_count": record.get("view_count") if record.get("view_count") is not None else existing.get("view_count"),
            "transcript": str(record.get("transcript") or existing.get("transcript") or "")[:20_000],
            "av_observations": str(record.get("av_observations") or existing.get("av_observations") or "")[:12_000],
            "pacing": dict(record.get("pacing") or existing.get("pacing") or {}),
            "tags": list(record.get("tags") or existing.get("tags") or [])[:20],
            "style_notes": str(record.get("style_notes") or existing.get("style_notes") or "")[:2000],
            "updated_at": now,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO youtube_references (
                    video_id, title, channel, playlist_id, playlist_title, url,
                    duration_s, view_count, transcript, av_observations,
                    pacing_json, tags_json, style_notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    title = excluded.title,
                    channel = excluded.channel,
                    playlist_id = excluded.playlist_id,
                    playlist_title = excluded.playlist_title,
                    url = excluded.url,
                    duration_s = excluded.duration_s,
                    view_count = excluded.view_count,
                    transcript = excluded.transcript,
                    av_observations = excluded.av_observations,
                    pacing_json = excluded.pacing_json,
                    tags_json = excluded.tags_json,
                    style_notes = excluded.style_notes,
                    updated_at = excluded.updated_at
                """,
                (
                    merged["video_id"],
                    merged["title"],
                    merged["channel"],
                    merged["playlist_id"],
                    merged["playlist_title"],
                    merged["url"],
                    merged["duration_s"],
                    merged["view_count"],
                    merged["transcript"],
                    merged["av_observations"],
                    json.dumps(merged["pacing"]),
                    json.dumps(merged["tags"]),
                    merged["style_notes"],
                    now,
                ),
            )
        return merged

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "video_id": row["video_id"],
            "title": row["title"],
            "channel": row["channel"],
            "playlist_id": row["playlist_id"],
            "playlist_title": row["playlist_title"],
            "url": row["url"],
            "duration_s": float(row["duration_s"] or 0.0),
            "view_count": row["view_count"],
            "transcript": row["transcript"],
            "av_observations": row["av_observations"],
            "pacing": json.loads(row["pacing_json"] or "{}"),
            "tags": json.loads(row["tags_json"] or "[]"),
            "style_notes": row["style_notes"],
            "updated_at": float(row["updated_at"]),
        }

    def get(self, video_id: str) -> dict[str, Any] | None:
        vid = extract_video_id(video_id)
        if not vid:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM youtube_references WHERE video_id = ?", (vid,)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_references(
        self,
        *,
        playlist: str = "",
        query: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit or 20), 100))
        pl = (playlist or "").strip()
        q = (query or "").strip().lower()
        with self._lock, self._connect() as conn:
            if pl:
                pid = extract_playlist_id(pl) or pl
                rows = conn.execute(
                    """
                    SELECT * FROM youtube_references
                    WHERE playlist_id = ? OR lower(playlist_title) LIKE ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (pid, f"%{pl.lower()}%", lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM youtube_references ORDER BY updated_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        items = [self._row_to_dict(r) for r in rows]
        if q:
            items = [
                it for it in items
                if q in f"{it['title']} {it['channel']} {it['playlist_title']} {it['transcript']} {it['av_observations']} {it['style_notes']}".lower()
            ]
        return items
