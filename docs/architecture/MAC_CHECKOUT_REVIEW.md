# Mac checkout migration and merge review

**Decision pending.** The Mac checkout replaces the client and changes the agent runtime in the same branch. Review the client retirement, authority changes, data upgrade and redistribution separately before merging. This is a source inventory. Installed behavior still needs acceptance on the proposed commit.

## What was compared

The December 11, 2026 review used the following Git objects. Counts treat a rename as one removal and one addition.

| Comparison | Changed paths | Inserted / deleted lines | Why it matters |
| --- | ---: | ---: | --- |
| `origin/master` at `3f243b8fb` to `origin/dev-0.0.8` at `0394cde4a` | 873 | 150,214 / 30,272 | Still contains Studio and Nexus. The sole removed path is Studio's `work/WorkTabs.tsx`. |
| Same target to local `294a19f32` | 7,678 | 1,548,091 / 134,574 | Includes 14 more commits, client removal, the workbench port, Mac host, runtime changes and benchmark runner. |

The target was the merge base. The target reports 1.0.7 and the development checkout reports 0.0.8. Check revision and release channel before interpreting version order or enabling an updater.

**Uncommitted boundary.** The local checkout also contained Swift Awake and Work menu files, browser onboarding, history, routines, workspace and animation files, Gateway routes, loop changes, tests and separate authentication work. Neither comparison includes those edits. An import from an untracked file can pass locally and break a fresh checkout. Keep guest and proxy changes in their own review. Exclude local scratch directories, private data and build output.

Before approval, fetch the intended refs, record the candidate SHA and repeat the inventory against the actual candidate. Use a clean checkout for acceptance.

```sh
git fetch origin master dev-0.0.8
git rev-parse origin/master origin/dev-0.0.8 HEAD
git merge-base origin/master HEAD
git rev-list --left-right --count origin/dev-0.0.8...HEAD
git diff --no-renames --shortstat origin/master HEAD
git diff --no-renames --name-status origin/master HEAD
git diff --no-renames --numstat origin/master HEAD | awk '$1 == "-"'
git status --short --untracked-files=all
```

If the merge base moves away from the target, also inspect target-only changes and the proposed merge result. Recheck workflows, generated contracts and the packaged file list after resolving conflicts.

## Changes and compatibility

The following five groups account for all 7,678 paths in the local committed comparison.

| Paths | Change | What a maintainer should verify |
| ---: | --- | --- |
| 6,415 | New [frontend/web](../../frontend/web/) workspace. The browser build uses Vite. The imported tree also contains Electron code, documentation, plugins and upstream tests. | Trace each advertised action through the local adapter to an actual Jaeger route. The upstream desktop README and installer links describe a different product. |
| 655 | Removed `jaeger_ai/interfaces` including 337 Studio, 158 Nexus, 86 macOS shell and 73 older UI files plus the package initializer. | Review the retirement list below with users of the target branch. Preserve originals and unsaved work before switching. |
| 170 | Removed the six `packages/jaeger-ui-*` packages for avatar, features, kit, office, protocol and SDK. | Update importers, extension authors and build scripts. Test wire compatibility independently of the removed TypeScript SDK. |
| 327 | Other package changes including Gateway, authority, ACP, rooms, cognition, agent loop, providers, tools, voice, hardware, wake, satellite and choreography. | Review the runtime gates below independently of the browser port. |
| 111 | Remaining changes include CLI and install tools, app entry points, workflows, tests, docs, rules, examples, Stream Deck tools and skills. | Replace references to the former `apps/web` and `apps/macos` symlinks. The new Mac directory contains Swift sources. The old standalone Mac builders and several Nexus and device tests were removed. Require equivalent acceptance evidence for retained behavior. |

### Target features and retired pages

The target's `jaeger_ai/interfaces/studio/web/src/navigation.tsx`, `operator-pages/` and `jaeger_ai/interfaces/nexus/web/src/` are the comparison points. Inspect a retired file without restoring it using `git show 3f243b8fb:jaeger_ai/interfaces/studio/web/src/navigation.tsx`.

| Previous use | Current path or migration gap |
| --- | --- |
| Studio conversation history, tabs, workspaces, model and permission controls | Start at the Gateway root. Reopen an older session, check its project, provider and model, send a message, reconnect and verify the stored reply. Test file and Git actions against a disposable project. Old tab positions, browser drafts and pane preferences have no guaranteed importer. |
| Work board, OEE, tasks, goals, sub-agents, autonomy, proposals and scheduled tasks | Check stored jobs and next runs before allowing scheduled work. Confirm who owns each run and where its result lands. The local adapter rejects session goals and loops. Require a real create, run, cancel and recovery test before claiming parity. |
| Studio settings, identity, memory, instructions, helpers, skills, plugins, tools, integrations, voice and device controls | Preserve the profile. Compare each required setting after restart and test the resulting behavior. Listing plugins does not establish installation support. Account sign-in, payments and changing plugins remain unsupported in the local adapter. |
| Animatronics stage, scenes, motion, bitmap editors, robot outputs and avatar library | These pages were retired. Preserve custom packs and project files separately. Hardware packages remaining in the tree do not provide an editor. Keep hardware disconnected during ordinary migration checks. |
| Nexus Live Office, VRM stage, library, browser pane, logs, permission rules and work review | No automatic mapping from the old shell. Confirm replacement workflows individually. Prior room models, avatar videos and the demo VRM were removed. |
| Native window chrome, hotkeys, mobile layouts and old links | The Swift host loads the same Gateway page as the browser. Recheck close, reopen, quit, keyboard shortcuts, responsive layouts and navigation boundaries. Start fresh from the Gateway origin. Retire stale bookmarks and old launch entries only after rollback has been rehearsed. |

### Runtime review gates

- **Authority and workspace.** Inspect [policy ordering](../../packages/jaeger-authority/src/jaeger_authority/engine.py), tool scope and approval handling. Exercise owner and restricted actors, explicit deny rules, project boundaries, cancellations and denied side effects. Review standing grants, Full Access and guest isolation separately. Never infer approval from a visible button.
- **Gateway and agent loop.** Check the [canonical WebSocket route](../../packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py) against the browser contract. Test duplicate submissions, reconnect and replay, interrupted tools, queued turns and persisted evidence. Confirm two conversations stay responsive while a delegate runs. Check ACP continuation, room handoffs and scheduled delivery without duplicate actions.
- **Models and resources.** Verify the exact served model, error reporting and fallback behavior with a local provider, then each advertised configured route. Confirm switching engines releases the previous heavy model. Keep voice, camera, device, satellite and Stream Deck acceptance separate. The [CLI](../../jaeger_ai/cli.py) defaults optional workers off with the installed UI and Core, and defaults embodiment off with the UI.
- **Packaging and CI.** At `294a19f32` the workflows cover Python and Core without the new browser or Mac host gates. The checkout adds CI jobs for those paths. Require results on the final revision. Check branch triggers, version and tag alignment, dependency updates for the Bun workspace, clean Core isolation and full installation. Verify both the browser and Swift app use the intended Gateway build. Source tests, the installed-agent benchmark and an ad hoc signed local Swift app are separate from a distributable Mac release.

## Vendored code and binary assets

The reference was [Hermes Agent at 2e0157dd9](https://github.com/NousResearch/hermes-agent/tree/2e0157dd930767521e3f9ed1a7f61a7b59a0576d). Comparing Git blob IDs at the same relative path after stripping `frontend/web/` matched 4,593 of 6,415 files. Review the remaining 1,822 as changed or unmatched paths. Matching bytes establish provenance for this comparison only.

All **142 added binary files** matched that reference. They comprise 100 PNG, 28 AVIF, four WebP, one JPEG, two ICNS, two ICO, three WOFF2 and two TTF files. Of these, 72 are desktop packaging assets, 28 are documentation images, one is public design material and 41 are under `src`. The 80 removed binaries include six Office GLBs, six avatar MP4s and a demo VRM. Review SVGs and other text assets separately. Git's binary classification does not inventory everything Vite ships.

1. Preserve [Nous Research's 2025 MIT text](../../frontend/web/LICENSE) and [2026 Bots plugin MIT text](../../frontend/web/apps/desktop/src/plugins/hermes-bots/LICENSE). The [root notices](../../THIRD_PARTY_NOTICES.md) describe earlier Hermes backend work. Update the distribution inventory for the frontend, plugin and transitive dependencies.
2. [Mona Sans and Oswald](../../frontend/web/apps/desktop/src/fonts/) have adjacent OFL files. The name tables in all three JetBrains Mono WOFF2 files identify version 2.305, copyright 2020 The JetBrains Mono Project Authors and SIL OFL 1.1. The candidate adds the matching notice and bundles all five license texts. Check screenshots, icons, avatars, pet artwork and the public background individually for branding and redistribution rights.
3. Check removed notices against surviving code and assets, especially AetherStudio's Mac shell, the Codex UI kit, three-vrm, patchmark and the Office package. Retain applicable credits when porting material back. Keep retired assets with their original notices in any archive.
4. Inspect actual bundles. [The build script](../../scripts/build-webui.py) installs the Vite output, while [Core packaging](../../scripts/build-core.py) selects backend source paths. Check which credits reach each artifact. Review upstream Electron, bootstrap, telemetry and update code for inclusion and runtime reachability before packaging. A source license file alone does not prove inclusion in a packaged artifact.

## Upgrade and rollback

1. **Record the working environment.** Save the old revision, package versions, launch method, profile, workspace, configured endpoints and UI cache generation. Check for running turns, routines and queued side effects. Finish or safely pause work. Save drafts and export irreplaceable project files before closing the old client.
2. **Back up while stopped.** Stop only the Gateway you own, via Control-C for a foreground process or its existing service manager. Closing the app window is insufficient. Make a private, restorable copy of the entire state directory, including SQLite sidecars, and separately preserve external workspaces, character packs and browser data. Full state defaults to `~/.jaeger`, Core to `~/.jaeger/core`. Check `JAEGER_STATE_DIR` overrides. The full directory can contain Core, environments and credentials such as `secrets.env`. Keep it out of Git and support logs.
3. **Rehearse separately.** Use an isolated Mac account or test machine with its own home, build cache, environment, writable project copy and unused Gateway port. Start with empty state, then a disposable copy of the old profile with external delivery disabled and credentials removed. Avoid shared live database files. Run the [source setup](../../README.md#start-on-an-apple-silicon-mac) at the exact candidate revision.
4. **Compare before cutover.** Verify a new reply, old and new chats after restart, a search beyond the first history page, model selection, workspace boundaries, approval denial, pending jobs and memory retrieval. Reopen the same chat in browser and app. Record missing pages or lost settings. Stop if data disappears, a write repeats or a required workflow lacks a replacement.
5. **Roll back as a unit.** Stop the candidate, preserve its post-upgrade state separately and retain any new user work. Restore the previous checkout or installer, matching dependencies, UI build, launch configuration and pre-upgrade state into their original locations. Avoid running old code against a database already migrated by the candidate. Start only the old owner and verify history, model, workspace and job status before resuming automation. Reconcile changes made after the backup manually. A database restore cannot undo an external action.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| API responds but no chat page | Run `./jaeger doctor`. Core is API-only. Check `JAEGER_UI_DIST` first, then the `current` file under `JAEGER_UI_CACHE` or `~/.cache/jaeger/web`. Its selected generation needs `dist/index.html`. Rebuild from the matching full checkout and restart the intended Gateway after saving work. |
| Mac app will not open | Confirm the browser root serves HTML, check `xcrun --find swiftc`, and inspect the launch error. The [Mac builder](../../jaeger_ai/macos_app.py) caches the host separately under `~/.cache/jaeger/macos`. |
| Model list is empty or verification fails | Check the provider has a chat model loaded and the Gateway can reach it. Defaults are Ollama on port 11434 and oMLX on 8000. Check `OLLAMA_HOST` or `OMLX_BASE_URL` and credentials. A listed model or health response alone cannot verify inference. If the UI requests a Gateway update, align the two revisions before retrying. |
| Missing history or conflicting process | Check the selected profile, state directory, account and port. Identify the owner before stopping anything. Preserve the database and lock files. Do not reset the profile to fix a connection issue. |
| A control reports it is disconnected | Check the [HTTP adapter](../../frontend/web/apps/desktop/src/lib/workbench-http.ts) and [chat adapter](../../frontend/web/apps/desktop/src/lib/workbench-chat.ts). Record the action and response without secrets. An unsupported action requires integration work. |

### Session recovery

If the local Gateway cannot read a chat, stop that Gateway before copying its state directory. Preserve the original directory and make a second copy for inspection. Include any SQLite WAL and SHM files alongside the database. Work on the copy only. For a remote host, ask its operator to check the corresponding database.

With the SQLite command line installed, replace the example path with the path to the copy.

```sh
sqlite3 -readonly /path/to/copy/modular_gateway.sqlite3 "PRAGMA quick_check;"
```

An `ok` result checks database structure only. It does not establish that every message was saved. If the check reports damage or the file cannot be opened, retain both copies. Test a known good backup in an isolated state directory with the matching Jaeger version before deciding whether to restore it. Keep the current data until you have confirmed the chats you need.
