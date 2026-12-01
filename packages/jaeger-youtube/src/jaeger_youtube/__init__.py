"""jaeger-youtube: flagship YouTube Channel Studio & 32 GB phased research pack."""

from .browse import YouTubeBrowserSession
from .data_api import search_public_videos
from .feed import FeedItem, FeedSource, FeedStore, parse_feed_xml, resolve_feed_url
from .production import ArchivedMediaItem, MediaArchiveStore, export_episode_to_otio
from .research import (
    YouTubeReferenceLibrary,
    extract_playlist_id,
    extract_video_id,
    fetch_playlist_items,
    fetch_video_captions,
    measure_scene_pacing,
    retrieve_video_to_intake,
    search_videos_hybrid,
    synthesize_style_brief,
)
from .studio import (
    AREAS,
    DEFAULT_MODEL,
    EPISODE_STAGES,
    EpisodeRecord,
    PHASES,
    STEPS,
    VLM_PREFS,
    YouTubeStudioStore,
    build_default_timeline,
    plan_phased_research,
    probe_youtube_toolchain,
)

__all__ = [
    "AREAS",
    "ArchivedMediaItem",
    "DEFAULT_MODEL",
    "EPISODE_STAGES",
    "EpisodeRecord",
    "FeedItem",
    "FeedSource",
    "FeedStore",
    "MediaArchiveStore",
    "PHASES",
    "STEPS",
    "VLM_PREFS",
    "YouTubeStudioStore",
    "YouTubeReferenceLibrary",
    "build_default_timeline",
    "export_episode_to_otio",
    "extract_playlist_id",
    "extract_video_id",
    "fetch_playlist_items",
    "fetch_video_captions",
    "measure_scene_pacing",
    "parse_feed_xml",
    "plan_phased_research",
    "probe_youtube_toolchain",
    "resolve_feed_url",
    "retrieve_video_to_intake",
    "search_public_videos",
    "search_videos_hybrid",
    "synthesize_style_brief",
]
