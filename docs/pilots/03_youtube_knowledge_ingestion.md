# Wave 4 Pilot 03 — YouTube Playlist Knowledge Ingestion & Verified Cleanup

- **Priority:** 3 (Wave 4 Owner-Gated Pilot — Autonomous Intelligence & Knowledge)
- **Registry IDs Covered:** `D-02` (YouTube playlist knowledge extraction & owner-approved verified cleanup), `D-01` (Continuous learning from approved sources & unified cited knowledge retrieval)
- **Qualification Track:** `software_hermes`
- **Evidence Directory (outside repo):** `~/.jaeger/pilots/03_youtube_knowledge_ingestion/`
- **Safety Posture:** Preflight commands are **strictly read-only**. Playlist cleanup (removing videos from a YouTube playlist) is **strictly owner-gated** and MUST ONLY execute on a dedicated test playlist **after** ingested notes and SHA-256 verification receipts are confirmed on disk.

---

## 1. Preconditions & Owner Gate

1. Live Jaeger Gateway is running on `http://127.0.0.1:33418`.
2. Create a small dedicated **test playlist** (e.g., `Jaeger-KB-Pilot-Test`) containing **3–5 public videos** with available transcripts — do NOT point the first live pilot at your main Watch Later or archival playlists.
3. Confirm YouTube OAuth/cookie credentials (only if testing authenticated cleanup) are scoped to the owner account and never written into the repo.

---

## 2. Read-Only Preflight Verification Script (Zero Live Mutations)

```bash
set -euo pipefail
OUT="$HOME/.jaeger/pilots/03_youtube_knowledge_ingestion"
mkdir -p "$OUT"
KEY="$(cat "$HOME/.jaeger/run/gateway-client.key")"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Read-only YouTube tools & playlist-KB status endpoints
curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/youtube/tools | tee "$OUT/preflight_youtube_tools_${TS}.json"

curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/youtube/playlist-kb/status | tee "$OUT/preflight_playlist_kb_${TS}.json"

# 2. Read-only automated route & unified-knowledge tests
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(printf '%s:' packages/*/src)$PWD" \
  "$HOME/.jaeger/venv/bin/python" -B -m pytest -p no:cacheprovider -q \
  packages/jaeger-gateway/tests/test_youtube_kb_routes.py \
  packages/jaeger-memory/tests/test_unified_knowledge.py \
  | tee "$OUT/preflight_pytest_${TS}.log"
```

---

## 3. Owner-Executed Live Pilot Protocol

1. **Snapshot Original Playlist (Read-Only):** Export the list of video IDs, titles, and URLs from `Jaeger-KB-Pilot-Test` into `~/.jaeger/pilots/03_youtube_knowledge_ingestion/original_playlist_snapshot.json` before any ingestion or cleanup.
2. **Ingest Without Cleanup (`cleanup=false`):**
   - Trigger playlist KB ingestion on `Jaeger-KB-Pilot-Test` with cleanup explicitly disabled.
   - Verify transcript extraction, structured summary notes, timestamps, and source URLs are saved locally in Jaeger's SQLite WAL / knowledge directory.
3. **Cited Knowledge Retrieval Check (`D-01`):**
   - In a fresh Jaeger session, ask two specific technical questions answerable only from the ingested pilot videos.
   - Verify Jaeger retrieves the ingested knowledge and cites the exact video title/URL and note ID without hallucinating uningested details.
4. **Fail-Closed Pre-Cleanup Verification:**
   - Attempt cleanup on a synthetic/missing-note video ID and verify Jaeger refuses to remove any video that lacks a verified local KB artifact.
5. **Owner-Approved Verified Cleanup (`D-02`):**
   - Review the cleanup proposal listing only videos with confirmed local KB notes.
   - Explicitly approve removal of **1–2** videos from `Jaeger-KB-Pilot-Test`.
   - Confirm those exact videos are removed from the test playlist, the remaining unapproved videos are untouched, and the local KB notes remain intact and searchable.

---

## 4. Objective Pass / Fail Acceptance Checklist

| # | Criterion | Target | Pass / Fail | Evidence Path / Notes |
|---:|---|---|---|---|
| 1 | Read-only preflight (`/v1/youtube/*` + `pytest`) clean | 0 errors | `[ ]` | `preflight_*` |
| 2 | Original test playlist snapshot saved prior to run | All video IDs recorded | `[ ]` | `original_playlist_snapshot.json` |
| 3 | All 3–5 test videos ingested with structured notes & source citations | 100% ingested | `[ ]` | KB export / status JSON |
| 4 | Fresh session answers 2 queries with accurate video citations | Verified citations | `[ ]` | Session transcript |
| 5 | Unverified video cleanup rejected fail-closed | 0 unverified removals | `[ ]` | Error / refusal receipt |
| 6 | Owner-approved cleanup removes only approved verified videos | Exact diff match | `[ ]` | Post-cleanup snapshot |
| 7 | Local KB notes remain intact after playlist removal | Still queryable | `[ ]` | Retrieval screenshot |

---

## 5. Rollback & Registry Update

- **Rollback:** Re-add the 1–2 test video URLs from `original_playlist_snapshot.json` back into `Jaeger-KB-Pilot-Test`. No main user playlists were touched.
- **Registry Promotion:** Update `D-02` (and `D-01` once multi-source intake is also verified) in `docs/requirements/master_registry.json` and run `"$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py`.
