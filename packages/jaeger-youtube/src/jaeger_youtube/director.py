"""Private stores and non-publishing production actions for the YouTube Director plugin."""

from functools import cached_property
from pathlib import Path
from typing import Any

from . import capture
from .director_media import DirectorMedia
from .finish import PARAMETERS, finish_video
from .production import MediaArchiveStore, export_episode_to_otio
from .studio import (
    EPISODE_STAGES,
    YouTubeStudioStore,
    plan_phased_research,
    probe_youtube_toolchain,
)

ACTIONS = (
    "list",
    "create",
    "get",
    "edit",
    "advance",
    "export_otio",
    "research_plan",
    "toolchain",
)
_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action"],
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "episode_id": {"type": "string", "maxLength": 64},
        "title": {"type": "string", "maxLength": 240},
        "topic": {"type": "string", "maxLength": 500},
        "hook": {"type": "string", "maxLength": 1000},
        "script_md": {"type": "string", "maxLength": 50000},
        "target_duration_s": {"type": "integer", "minimum": 30, "maximum": 14400},
        "stage": {
            "type": "string",
            "enum": [s for s in EPISODE_STAGES if s != "ready_to_publish"],
        },
        "source": {"type": "string", "maxLength": 512},
        "fps": {"type": "number", "minimum": 1, "maximum": 120},
    },
}


class Director(DirectorMedia):
    def __init__(self, state_dir: Path, model_slot):
        self.root = state_dir
        self.model_slot = model_slot
        self.browser_session = None

    def close(self):
        if self.browser_session is not None:
            self.browser_session.stop()
            self.browser_session = None

    @cached_property
    def episodes(self):
        return YouTubeStudioStore(self.root)

    @cached_property
    def archive(self):
        return MediaArchiveStore(self.root)

    def episode(self, args):
        try:
            return self._run(args)
        except (ValueError, KeyError, TypeError) as exc:
            return {
                "ok": False,
                "error": str(exc),
                "hint": "Check episode ID and action. Only the owner can approve publication.",
            }

    def _run(self, args):
        action = args.get("action")
        fields = _SCHEMA["properties"]
        if action not in ACTIONS or args.keys() - fields.keys():
            raise ValueError("Unsupported episode action or field.")
        for key, value in args.items():
            if fields[key]["type"] == "string" and (
                not isinstance(value, str)
                or len(value) > fields[key].get("maxLength", 64)
            ):
                raise ValueError(f"Invalid {key}.")
        if action == "toolchain":
            return {"ok": True, "tools": probe_youtube_toolchain([])}
        if action == "research_plan":
            if not args.get("source"):
                raise ValueError("A research source is required.")
            return {"ok": True, "plan": plan_phased_research(args["source"])}
        if action == "list":
            return {
                "ok": True,
                "episodes": [
                    {
                        "episode_id": e.episode_id,
                        "title": e.title[:240],
                        "stage": e.stage,
                        "assigned_role": e.assigned_role,
                    }
                    for e in self.episodes.list_episodes(limit=20)
                ],
            }
        changes = {
            k: args[k] for k in ("title", "topic", "hook", "script_md") if k in args
        }
        if action == "create":
            seconds = args.get("target_duration_s", 480)
            if (
                type(seconds) is not int
                or not 30 <= seconds <= 14400
                or not changes.get("title", "").strip()
            ):
                raise ValueError("Supply a title and 30–14400 seconds.")
            episode = self.episodes.create_episode(**changes, target_duration_s=seconds)
        else:
            eid = args.get("episode_id", "")
            episode = self.episodes.get_episode(eid)
            if episode is None:
                raise ValueError("Episode not found.")
            if action == "edit":
                episode = self.episodes.edit_draft(eid, **changes)
            elif action == "advance":
                stage = args.get("stage")
                if stage not in fields["stage"]["enum"]:
                    raise ValueError("Choose a draft stage through approval_gate.")
                ok, reason, episode = self.episodes.advance_stage(
                    eid, target_stage=stage, owner_approved=False
                )
                if not ok:
                    raise ValueError(reason)
            elif action == "export_otio":
                fps = args.get("fps", 24)
                if type(fps) not in (int, float) or not 1 <= fps <= 120:
                    raise ValueError("Invalid frame rate.")
                return {"ok": True, "otio": export_episode_to_otio(episode, fps=fps)}
        result = episode.to_dict()
        result["script_truncated"] = len(result["script_md"]) > 4000
        result["script_md"] = result["script_md"][:4000]
        return {"ok": True, "episode": result}


def register_studio(ctx):
    director = Director(ctx.state_dir, ctx.model_slot)
    ctx.register_service("studio", director)
    ctx.register_tool(
        "episode",
        director.episode,
        parameters=_SCHEMA,
        description="Manage episodes, write hooks and scripts, plan research, advance to owner review or export an OTIO timeline. No publishing.",
    )

    ctx.register_tool(
        "finish_video",
        lambda args: finish_video(director, args),
        parameters=PARAMETERS,
        description="Add original WAV narration to a Director cut, verify both tracks and archive a local MP4 for owner review.",
    )

    ctx.register_tool(
        "capture_window",
        lambda args: capture.capture_window(director.root, args),
        parameters=capture.PARAMETERS,
        description="For long references, capture only 12 seconds from a public YouTube URL. Then study_video on the returned filename from 0. Capture alone does not watch it.",
    )
