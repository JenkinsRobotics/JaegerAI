# Profile isolation and interrupted upgrade

On 2026-12-11 the Gateway packages and composer draft codec matched local
candidate tree `75212da1958c08a8ddbcf4830cea7f86eceacf83`. The two
rehearsals below passed on Apple Silicon. Each used separate temporary homes,
projects and processes. The prior source came from a pinned local Git archive.
The test loaded the real Gateway runtime and checked module locations before
opening any profile. It cleared inherited configuration, disabled optional
integrations and denied Python socket connections in the runtime workers.
All user data and credentials were synthetic. No inference was requested.

| Starting point | Profile upgrade and recovery | Rollback to prior runtime | Browser draft |
|---|---|---|---|
| Local master snapshot `3f243b8fb` | Passed | Passed | Older client predates the workbench draft store. Its draft migration remains unverified. |
| Previous workbench `294a19f32` | Passed | Passed | Passed with the prior and current draft stores in Chromium |

## What passed

- **B06.** Start a second home after populating the first. Verify generic
  Jaeger and Owner labels, the shipped personality and mission, no imported
  characters, custom rules, saved credentials, model pins, transcripts,
  pending approvals, scheduled jobs, first wake or journal. Only that
  home's project appears in the initial folder grants. Populate the second
  home with the same chat IDs and different data. Reopen both and check
  their records and files for crossovers.
- **B07.** Copy the stopped home, workspace, database sidecars and browser
  state. Verify SHA-256 for every copied file. Interrupt a child process
  at the real SQLite change to `requests.journal_eligible`. Confirm the
  new Awake table exists, the request change is incomplete, and the prior
  requests and transcript remain intact. Restart and check SQLite integrity,
  foreign keys and the migrated approval generation.
- Compare 104 message rows including timestamps, Unicode text, roles and
  ordering. Verify search, workspace, pin metadata, a saved read-only folder,
  a denied standing grant and a pending schedule proposal. The proposal
  remains pending and no job starts. Identity, credentials, provider pins,
  routing and permission files match their original bytes.
- A running request becomes failed with one interruption handoff and its
  saved tool receipt. A queued request becomes interrupted. Reusing the
  same request IDs returns existing records. Another startup creates no
  duplicate handoff.
- Neither prior version had Awake tables. The upgrade leaves the first wake
  unset and old requests out of the journal. Explicitly enable journaling,
  change scene settings, wake once and save one completed receipt. Verify
  the same first-wake timestamp, settings and journal entries on restart.
- Preserve the upgraded state separately. Restore the untouched backup at
  the original paths, compare every file again and start only the prior
  runtime on the restored copy. Chromium also recovers the prior draft while
  the edited draft remains in the preserved candidate copy.

## Defaults and limits

The default profile includes built-in policy entries. Both sources enable
`fleet_compute`, `workspace_feature_dev`, `nas_scout_and_quarantine`,
`draft_staging` and `cloud_budget_envelope` with a reversible-only flag.
The default project grant covers `find_metadata` and `audit_secrets`. This
test checks isolation and persistence. The safety and intended scope of
these defaults need separate review before release.

This covers the modular runtime with development dependencies. Full installer
and dependency rollback, service registration, old Studio or Nexus client
storage, login Keychain, displayed WebKit state, attachments and real provider
calls remain outside this test. The browser check uses two fresh contexts at
one origin and actual localStorage with the production draft codec. It does
not test sharing a browser profile between Gateway homes.

## Repeat

Use a development checkout containing both pinned Git objects, Python 3.12
with the full runtime dependencies, Bun and Playwright Chromium. The script
accepts `--candidate /path/to/checkout` to load another local source tree.
It creates and removes only its own temporary fixture.

```sh
python -B dev/scripts/check_profile_upgrade.py --baseline master
python -B dev/scripts/check_profile_upgrade.py --baseline workbench --drafts
```

For an actual installation follow the
[Mac upgrade and rollback guide](../../docs/architecture/MAC_CHECKOUT_REVIEW.md#upgrade-and-rollback).
Keep the previous checkout and complete backup together. Preserve any new
work before restoring an earlier profile. A database restore cannot undo an
external action.
