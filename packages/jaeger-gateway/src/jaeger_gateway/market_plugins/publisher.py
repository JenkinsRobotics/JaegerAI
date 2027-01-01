"""Agent preparation and read-only reports. Only the local owner can confirm a transfer."""

import hashlib
import json
import secrets
import subprocess
import threading
import time
from datetime import date, datetime, timezone
from http.client import HTTPSConnection, HTTPException
from tempfile import TemporaryFile
from urllib.parse import urlencode, urlsplit

from jaeger_gateway.market_plugins.production import media_path, probe

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/yt-analytics.readonly https://www.googleapis.com/auth/youtube.readonly"


def _request(
    host, path, token, *, method="GET", body=None, headers=None, location=False
):
    conn = HTTPSConnection(host, timeout=90)
    try:
        conn.request(
            method,
            path,
            body=body,
            headers={"Authorization": "Bearer " + token, **(headers or {})},
        )
        res = conn.getresponse()
        if res.status not in (200, 201):
            raise ValueError(
                f"YouTube returned HTTP {res.status}. Verify the channel before preparing another upload."
            )
        if location:
            return res.getheader("Location", "")
        return json.loads(res.read(1048576))
    except (OSError, HTTPException, json.JSONDecodeError) as exc:
        raise ValueError(
            "YouTube response unavailable. Check the channel before retrying."
        ) from exc
    finally:
        conn.close()


def _upload(token, metadata, stream, size, check):
    url = _request(
        "www.googleapis.com",
        "/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status&notifySubscribers=false",
        token,
        method="POST",
        body=json.dumps(metadata).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        },
        location=True,
    )
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or target.netloc
        not in {"www.googleapis.com", "youtube.googleapis.com", "upload.youtube.com"}
        or not target.path.startswith("/upload/")
    ):
        raise ValueError("Unexpected upload destination.")
    check()

    def chunks():
        while chunk := stream.read(1024**2):
            check()
            yield chunk

    result = _request(
        target.netloc,
        target.path + "?" + target.query,
        token,
        method="PUT",
        body=chunks(),
        headers={"Content-Length": str(size), "Content-Type": "video/mp4"},
    )
    if not result.get("id"):
        raise ValueError("Missing receipt. Check YouTube Studio before retrying.")
    return {"ok": True, "video_id": result["id"], "status": result.get("status", {})}


def _channel(token):
    data = _request(
        "www.googleapis.com", "/youtube/v3/channels?part=snippet&mine=true", token
    )
    items = data.get("items", [])
    if len(items) != 1 or not items[0].get("id"):
        raise ValueError("Connect a single YouTube channel before reviewing an upload.")
    return {"id": items[0]["id"], "name": items[0]["snippet"]["title"]}


def _schedule(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not when.tzinfo or when <= datetime.now(timezone.utc):
        raise ValueError("Supply a future publication time with a timezone.")
    return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Publisher:
    def __init__(self, root):
        self.root = root
        self.pending = {}
        self.lock = threading.Lock()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            self.pending.clear()

    def _paths(self):
        folder = self.root / "secrets"
        token = folder / "youtube_publisher_token.json"
        client = folder / "youtube_oauth_client.json"
        if any(p.is_symlink() for p in (folder, client, token)):
            raise ValueError("Use local OAuth configuration.")
        return token, client

    def connect(self):
        from jaeger_youtube.playlist_kb_store import connect_youtube_write_oauth

        token, client = self._paths()
        connect_youtube_write_oauth(client_path=client, token_path=token, scope=SCOPES)
        with self.lock:
            self.pending.clear()
        return {"ok": True}

    def _token(self):
        from jaeger_youtube.playlist_kb_store import load_youtube_write_token

        token = load_youtube_write_token(
            *self._paths(), required_scopes=tuple(SCOPES.split())
        )
        if not token:
            raise ValueError(
                "Connect YouTube Publisher with the local owner account first."
            )
        return token

    def analytics(self, args):
        start = date.fromisoformat(args["start"])
        end = date.fromisoformat(args["end"])
        if not 0 <= (end - start).days <= 365:
            raise ValueError("Choose up to one year of dates in order.")
        query = urlencode(
            {
                "ids": "channel==MINE",
                "metrics": "views,estimatedMinutesWatched",
                "startDate": start,
                "endDate": end,
            }
        )
        data = _request(
            "youtubeanalytics.googleapis.com", "/v2/reports?" + query, self._token()
        )
        return {
            "ok": True,
            "period": [str(start), str(end)],
            "metrics": ["views", "estimatedMinutesWatched"],
            "rows": data.get("rows", []),
        }

    def prepare(self, args):
        path = media_path(self.root, "creator-drafts", args["file"], {".mp4"})
        title = args["title"].strip()
        desc = args.get("description", "")
        privacy = args.get("visibility", "private")
        if (
            privacy not in ("private", "unlisted", "public")
            or not title
            or len(title) > 100
            or len(desc.encode()) > 5000
            or any(c in title + desc for c in "<>")
        ):
            raise ValueError("Check title, description and visibility.")
        status = {"privacyStatus": privacy}
        if "publish_at" in args:
            if privacy != "private":
                raise ValueError("Scheduled videos must start private.")
            status["publishAt"] = _schedule(args["publish_at"])
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        plan = {
            "file": path.name,
            "sha256": digest,
            "media": probe(path),
            "metadata": {
                "snippet": {"title": title, "description": desc},
                "status": status,
            },
        }
        key = secrets.token_hex(16)
        with self.lock:
            if self.closed:
                raise ValueError("Publisher disabled.")
            if len(self.pending) >= 32:
                self.pending.pop(next(iter(self.pending)))
            self.pending[key] = (time.monotonic() + 1800, json.dumps(plan))
        return {
            "ok": True,
            "review_id": key,
            "review_page": "/v1/plugins/youtube-publisher/studio",
            "state": "awaiting_owner_review",
            "expires_in_seconds": 1800,
            **plan,
        }

    def review(self, key, confirmation=None):
        with self.lock:
            expires, data = self.pending.get(key, (0, ""))
            if self.closed or expires <= time.monotonic():
                raise ValueError("Review expired or already used.")
            plan = json.loads(data)
            if confirmation is not None:
                if (
                    confirmation != {"confirm_upload": True, "review": plan}
                    or confirmation["confirm_upload"] is not True
                ):
                    raise ValueError("Confirm the complete, unchanged review.")
                del self.pending[key]
        return plan

    def owner_review(self, key):
        plan = self.review(key)
        return {**plan, "channel": _channel(self._token())}

    def confirm(self, key, body, check):
        if body.get("confirm_upload") is not True or not isinstance(
            body.get("review"), dict
        ):
            raise ValueError("Review and confirm this upload first.")
        reviewed = dict(body["review"])
        channel = reviewed.pop("channel", None)
        if not channel:
            raise ValueError("Review the destination channel first.")
        plan = self.review(key, {**body, "review": reviewed})
        path = media_path(self.root, "creator-drafts", plan["file"], {".mp4"})
        with TemporaryFile(dir=path.parent) as snapshot, path.open("rb") as src:
            digest = hashlib.sha256()
            while chunk := src.read(1024**2):
                if snapshot.tell() + len(chunk) > 8 * 1024**3:
                    raise ValueError("Review file grew beyond the size limit.")
                check()
                digest.update(chunk)
                snapshot.write(chunk)
            if digest.hexdigest() != plan["sha256"]:
                raise ValueError("The file changed. Prepare a new review.")
            size = snapshot.tell()
            snapshot.seek(0)
            token = self._token()
            if channel != _channel(token):
                raise ValueError("Destination changed. Prepare a new review.")
            if when := plan["metadata"]["status"].get("publishAt"):
                _schedule(when)
            check()
            return _upload(token, plan["metadata"], snapshot, size, check)


def register_publisher(ctx):
    publisher = Publisher(ctx.state_dir)
    ctx.register_service("publisher", publisher)

    def tool(name, handler, description, required, properties):
        def call(args):
            if (
                args.keys() - properties.keys()
                or set(required) - args.keys()
                or any(not isinstance(v, str) for v in args.values())
            ):
                return {"ok": False, "error": "Check the expected string parameters."}
            try:
                return handler(args)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            except (OSError, HTTPException, subprocess.SubprocessError, RuntimeError):
                return {
                    "ok": False,
                    "error": "Check local media, FFprobe and the YouTube connection.",
                }

        ctx.register_tool(
            name,
            call,
            read_only=name == "channel_analytics",
            description=description,
            parameters={
                "type": "object",
                "required": required,
                "additionalProperties": False,
                "properties": properties,
            },
        )

    string = {"type": "string"}
    tool(
        "prepare_upload",
        publisher.prepare,
        "Prepare a local creator-drafts MP4 for owner review. No upload. Optional publish_at is an ISO timestamp with timezone.",
        ["file", "title"],
        {
            "file": string,
            "title": string,
            "description": string,
            "visibility": {"type": "string", "enum": ["private", "unlisted", "public"]},
            "publish_at": string,
        },
    )
    tool(
        "channel_analytics",
        publisher.analytics,
        "Read authorized channel views and minutes watched for YYYY-MM-DD dates.",
        ["start", "end"],
        {"start": string, "end": string},
    )
