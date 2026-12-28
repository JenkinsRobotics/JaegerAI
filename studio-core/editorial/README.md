# Studio Core — editorial contract 1.0

Run from this directory with Python 3.12 and requirements.txt installed:

    python3 episode.py fixture.json
    python3 -m unittest -v

fixture.json is synthetic metadata, not an episode. Use episode.py in addition to the JSON Schema for cross-reference, timing and approval checks. CLI exits nonzero on invalid input. Success means structurally valid, including drafts, NOT permission to render or publish.

Identify a revision by (show_id, episode_id, revision); increment revision on edits. Scenes concatenate in array order. Cue frame is zero-based relative to scene start; simultaneous cues allowed. Camera, set and speaker IDs are logical names, not paths. All instructions are inert text. Facts require source IDs. Locator identifies the supporting passage or timestamp. No URL fetching or truth checks.

States: draft, in_review, changes_requested, approved. Only approved carries reviewer and sha256 (the CLI fingerprint: SHA-256 of sorted compact ASCII-escaped Python JSON excluding approval). All sources must be marked verified. Changes invalidate the recorded digest. This detects stale metadata, NOT forged approval: a trusted decision store, identity checks and transition enforcement must precede any automation. No renderer or publisher connected.
