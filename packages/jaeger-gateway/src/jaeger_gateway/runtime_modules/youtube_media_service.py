"""Preserve runtime entry points while keeping media work inside the enabled plugin."""

from typing import Any

from ..director_bridge import require_director


def watch_video(rt: Any, video_id: str, start: float, seconds: float, *, playlist: str = ""):
    return require_director(rt).watch_video(video_id, start, seconds, playlist=playlist)


def youtube_research_tool(rt: Any, args):
    return require_director(rt).youtube_research_tool(args)


def inspect_video_frames(rt: Any, media, scratch, duration):
    return require_director(rt).inspect_video_frames(media, scratch, duration)


def latest_playlist_video_tool(rt: Any, args):
    return require_director(rt).latest_playlist_video_tool(args)
