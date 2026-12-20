# JaegerAI for Mac · Main branch readiness

## 2026-12-19 Reassessment — JaegerAI `0.0.9` Beta Candidate (`release/0.0.9`)

**Recommendation for 19 December 2026 — Hold Public Merge/Publication Pending External Acceptance Trials.**
The `release/0.0.9` candidate (`1b8b1afd7`, reconciling `origin/master` `edf7b17ad` and `dev` `740eee768`) closes all engineering, static, automated test, packaging, and documentation gates, while keeping public release held on the remaining external hardware/account/soak trials documented in [Release Decision Report](../release-0.0.9/RELEASE_DECISION_REPORT.md) and [Release Evidence Ledger](../release-0.0.9/EVIDENCE_LEDGER.md).

- **Newly Closed on `release/0.0.9` (`Passed` / Automated Verified):**
  - **A01, A02, N01 (Passed):** `scripts/check_health.py` passes with `0 regressions` across 581 tracked files; `ruff check`, `gen_gateway_contracts.py --check`, `prompt_surface.py check`, package layering, and personal-data hygiene all pass.
  - **N02 (Passed — Automated Local):** Full 31-package + `tests` + `dev/tests` + `dev/benchmark` pytest suite passed **2,750 passed, 0 failed, 1 skipped**; `verify.sh voice` passed **8/8**; `verify.sh devtools` passed **22/22** canonical WS tests. (Python 3.11 matrix will also run on GitHub PR CI.)
  - **N03 (Passed — Automated Local):** Nexus `npm test` (**238 passed, 0 failed**, `check-boundary.mjs` passed), `npm run build` (`tsc --noEmit && vite build`), and all 4 native macOS Swift tests (`WorkMenuTest`, `ProjectPickerTest`, `SceneViewsTest`, `SandsBudgetTest`) passed; CI triggers updated for `0.0.9-dev` and `release/**`.
  - **N05 (Passed — Portable Core):** `scripts/build-macos-release.py` built `JaegerAI-0.0.9-macOS-AppleSilicon.zip` (codesigned `JaegerAI.app` v0.0.9 + POSIX `+x` `Install Jaeger AI.command`) and `jaeger-core-0.0.9.zip`, and `dev/tests/check_portable_core.py` verified clean install, Gateway tool turn, and restart replay across 545 installed files.
  - **B01, B02, D01, D03, D07, P05 (Substantially Advanced → Partial/Automated):** Feature reconciliation completed (`FEATURE_RECONCILIATION.md`); real `/v1/onboarding/readiness`, `/v1/intelligence/connections`, `/v1/intelligence/usage` (atomic 8-thread budget + 36-exhaustion failover + zero metered auto-conversion), `/v1/perception/policy` (`max_heavy_resident_models: 1`), and customer-first `README.md`, `RELEASE-NOTES.md`, `KNOWN-LIMITATIONS.md`, and `INSTALL_AND_ROLLBACK.md` landed and unit-verified.
- **Still Open / Blocking Public Release (116 of 123 checks remain open pending external/live trials):**
  - Clean Apple Silicon Mac fresh-install & notarization trial (`B03`, `B04`, `B06`, `B08`), live clean-account cloud subscription OAuth qualification (`D01–D03`, `I05`), physical iPhone Wi-Fi + cellular Hermes app trial (Phase 6 Blocker), 27-task live model battery (`A05`, `P02`, `P03`), 60-minute local perception soak, 1-workday stability soak (`N06`, `O01–O06`), and release-owner sign-off (`P06`).

---

**Historical Recommendation for 12 December 2026 — Hold.** The first product is a GitHub checkout that a new Mac user can install, use all day for real projects and trust while work runs in the background. GitHub currently calls the default branch `master`. This list uses “main” for that destination.

## Decision and evidence

- **Current Mac evidence.** On `87be67b02`, [the installed worker checks](MAC_WORKER_CHECK_2026-12-12.md) and [scorecard](../../dev/benchmark/workbench-qwen4-routing-2026-12-12.json) show **23/27 functional and 23/27 strict**. Four local browser profiles passed, and Qwen4 kept chatting while a simulated cloud reviewer worked. Roman numerals, tags, Boolean input and a CSV pipeline failed the original run. In a separate comparison at the larger server limit, Jaeger delivered two of those four and Hermes delivered one over budget. Keep the original score and use a separate profile for setup.
- **Earlier workbench evidence.** The [installed workbench check](MAC_STOP_CHECK_2026-12-12.md) and [scorecard](../../dev/benchmark/workbench-qwen4-stop-2026-12-12.json) cover `4201fec6e`. All four live Qwen4 browser trials passed. The full battery passed **21/27 functional and 21/27 strict**. Three misses involved code or completion, two lacked full model evidence and one exposed a test-counting error. The report records the follow-ups separately. Keep the current profile. The following run on `87be67b02` used the corrected benchmark.
- **Previous Mac evidence.** The [follow-up report](MAC_AGENT_CHECK_2026-12-12.md) and [sanitized ledger](../../dev/benchmark/workbench-qwen4-followup-2026-12-12.json) record **23/27 functional and 20/27 strict** on `ac3e326a3`. Rechecking scope removed one extra-file pass from the initial score. The [earlier 21/27 and 19/27 run](MAC_RELEASE_CHECK_2026-12-12.md) remains separate. On the rebuilt `dff37995a`, the ZIP install, both upgrade paths and Core replay passed. The installed Qwen4 score was **24/27 functional and 23/27 strict**. The subsequent `70907f8dd` classifier correction passed the exact billing replay. Keep the current installation and use a separate profile for first use.
- **Local dispatcher.** The real Qwen4 lead continued chatting while a read-only reviewer worked. The reviewer used a controlled loopback service. A real cloud provider, repeated runs on the final revision and sustained work in the regular Mac app remain open.
- **Earlier full battery.** In the [27-task battery](../../dev/benchmark/workbench-battery-2026-12-11.json), the installed J build passed **19 functional and 16 strict checks**. Eight tasks missed the functional rubric, including two timeouts. Three further tasks exceeded call limits. The [results and failure analysis](../../dev/benchmark/workbench-qualification.md) separate this from the earlier small comparison of Jaeger at 16/16 and Hermes at 15/16. The newer K installation passed four real-model file reads with saved replies and reload, plus two-worker UI checks with scripted replies. K passed two of three targeted retests. The CLI case failed again. K and L have matching product files. L passed the full local verification command. The identical desktop sources tested on J had 19,930 passing tests. None of this establishes a reliable workday. See the [design and research](WORKBENCH_AND_AWAKE.md) and [desktop switching checks](../../dev/benchmark/workbench-switching-report.md).
- **Fixes checked in K.** [Privacy and offline tests](../../dev/benchmark/workbench-privacy-report.md) cover C07 and D06 after unwanted external searches on D and a cross-chat disclosure to a local test provider on J. [Worker decisions and patch review](../../dev/benchmark/workbench-delegation-report.md) cover F06 and F08. [Local extensions](../../dev/benchmark/workbench-extensions-report.md) cover I06. [Mac menu and Stop](../../dev/benchmark/workbench-menu-report.md) cover F05 and the native controls. Passing the specific reproductions leaves the broader release checks open.
- **Scope.** Trust, Daily work, Awake and Release are separately testable. The full Mac and Awake proposal requires all four. Workbench success alone cannot qualify autonomous behavior. An optional service can pass its availability check by being off by default with an honest explanation. It earns no functional parity credit until exercised.
- **How to close a row.** Record the exact candidate commit, machine, app and model versions, test or reproduction steps, expected and actual result, and a link to sanitized evidence. For each critical user workflow, run three independent trials, then one with changed inputs. Keep failures and timeouts. A fix restarts affected trials. Apply static checks once per candidate.
- **Stop conditions.** Any data loss, unauthorized effect, wrong agent, project or model, duplicate write, private-data exposure or false success blocks approval regardless of the average score. Missing evidence keeps a required row open. Checking off a row never authorizes a push, merge or release.
- **Status key.** Passed means the row has specific candidate evidence. Failed means an observed miss. Gap means a missing or limited path found in source or UI. Partial means some evidence exists. Unproven means a sufficient test is absent. Blocked means a specific dependency prevented a meaningful test. Boxes track the final candidate, so even earlier successes need confirmation.

**120 of 123 checks remain open.** The [three static checks](MAC_RELEASE_CHECK_2026-12-12.md#static-checklist-evidence) passed on the candidate. Two checks have observed failures, 94 have partial evidence, 17 lack a sufficient test, six need implementation work and one is blocked. This is an evidence inventory. It does not measure a percentage of development completed.

### What to do first

1. **A05–A08 and P03.** Distinguish verified test files from inline checks and report why an inline check was inconclusive. Use failing assertions for invalid inputs, test boundaries and verify the public function with real reader output. Repeat the four failed projects with varied inputs and all 27 on the next candidate. Keep earlier failures visible.
2. **B, C, D06 and F.** Repeat the privacy, offline, interrupted action, delegated decision and independent review checks on the clean installation. Keep separate guest changes out of the candidate unless they receive their own review.
3. **E–J and O.** Start two projects in the native app, keep talking to the lead, steer and stop delegates, inspect their patches and recover after sleep and restart. Measure memory and latency on the real local model. Exercise every exposed control, including voice and provider setup. Record every fallback to another agent.
4. **K–M.** Validate the first wake, settings, shared and independent roles, opt-in memory, inactivity, lifetime and animation budget while working. An idle period must remain a genuine gap in the journal.
5. **N and P.** Repeat the comparisons on changed inputs, run native CI, test upgrade and rollback, review the removal of prior interfaces and make a separate release decision. A standalone distributable is outside this first checkout milestone.

### Historical baseline before implementation

- Local `dev-0.0.8` at `294a19f32` plus uncommitted changes. Local tracking refs showed 14 commits ahead of the development remote and 90 commits beyond `origin/master` at `3f243b8fb`. Those are local counts. Refresh both references before choosing the candidate.
- **Original check.** `bash scripts/verify.sh evals` stopped on two code-health findings. Running the remaining checks separately confirmed the generated Gateway and prompt contracts match. Of 29 evaluation and architecture tests, 28 passed and the code-health baseline failed for the same two findings.
- **Prior development evidence.** 79 targeted Python checks and 114 frontend tests passed, along with typechecking, a production web build and a Swift menu smoke test. Coder completed two turns in the same saved project across reload. These were separate runs on development snapshots. They do not establish a clean release candidate.
- **Behavior.** The last independently graded local Qwen3.5 9B comparison scored Jaeger 2/4 and Hermes 3/4. Both passed code repair and resume. The earlier handoff was 3/4 and 4/4. The latest Jaeger sample preceded the final routing changes. Separate browser trials checked both desktop web interfaces. Full native parity is open.

## Trust

### A. Known failures and proof of completion

- [x] **A01 · Passed** Split the 844-line canonical WebSocket route into cohesive Gateway modules. Pass the 800-line JH009 limit, generated contracts, reconnect and approval tests without raising the limit.
- [x] **A02 · Passed** Fix the JH001 silent handler in `omlx.py` at the SSD offload probe. On timeout or invalid JSON, expose a sanitized diagnostic, keep the conservative memory estimate and pass the health check.
- [ ] **A03 · Partial** Reconcile the supplied orders and refunds into `summary.json`. Independently read exactly two integer fields, `order_count=3` and `net_cents=4100`. Preserve both inputs and repeat with different records.
- [ ] **A04 · Partial** Honor the requested sequence for the broken inventory. Capture a failed run before editing, change only the input and rerun successfully. Require an attempt log showing failure then success and a verified total of 19.
- [ ] **A05 · Failed** Separate a finished request from a verified outcome in chat, worker results, menu and journal. Missing, stale, malformed or unreadable output must trigger bounded repair or an explicit incomplete result.
- [ ] **A06 · Partial** Test the verifier with a pre-existing output, changed protected test, partial write, nonzero command exit and a worker that incorrectly claims success. Reject each false positive.
- [ ] **A07 · Partial** Show the files changed, checks actually run, failures and remaining work. Trace the answer to the saved request, tool results and output that the user can open.
- [ ] **A08 · Partial** Interrupt a write or external request after dispatch but before its receipt. Recover the result or flag it for review. Never silently retry an effect with an unknown outcome.

### B. Candidate, installation and upgrades

- [ ] **B01 · Partial** Assemble an explicit candidate from reviewed files. Include new Swift, Python, UI and test files. Review staged guest auth independently. Exclude unrelated edits, private folders, tokens, histories, build caches and local test output.
- [ ] **B02 · Partial** Refresh the target and development refs. Review the full merge diff by subsystem, including removed pages, vendored code, binary assets, licenses and any features still used on the target branch.
- [ ] **B03 · Partial** On a clean Mac account, follow only the README from a fresh clone. Install with `./install.sh --profile full`, check `./jaeger doctor`, launch `./jaeger app` and complete a real file task without developer paths or old caches.
- [ ] **B04 · Partial** Test missing Python, Bun, command-line tools, unavailable model service, occupied port and interrupted installation. Give an actionable recovery step and verify a retry succeeds.
- [ ] **B05 · Partial** Prove all required package dependencies resolve from installed wheels. Reinstall at the same version and confirm the running Python modules, web assets and cached Mac host match the selected source.
- [ ] **B06 · Partial** Verify a blank profile starts without someone else's name, Soul, credentials, models, chats, permissions or project paths. Two independent homes must remain separate.
- [ ] **B07 · Partial** Upgrade a populated prior installation. Compare chat history, drafts, model pins, agent permissions, active work, first wake, journal and settings before and after. Exercise interrupted migration and documented rollback from a backup.
- [ ] **B08 · Partial** Check Git clone and source archive contents, including nested UI assets and notices. Advertise ZIP installation only after an extracted archive actually installs and launches. Keep runtime files outside the checkout.

### C. Authority, privacy and project isolation

- [ ] **C01 · Partial** Keep one Gateway in charge of sessions, tasks, approvals, identity, memory and event order. Prove opening the browser, Mac host and CLI together cannot double-run one request.
- [ ] **C02 · Partial** Test local owner, guest, independent specialist, admin and offline access. Verify denials on the actual Gateway and tool path, including direct API use. A role label cannot grant additional permissions.
- [ ] **C03 · Partial** Check the permission selector against actual reads, writes, shell commands, network activity and delegated tools. Deny, approve once, expire and revoke. Confirm a stale or unrelated approval cannot authorize another action.
- [ ] **C04 · Partial** Require explicit owner approval for sending, publishing, spending and other external effects. Use local test doubles first. Denial, disconnect or timeout must leave no unauthorized side effect.
- [ ] **C05 · Partial** Use two projects containing identical filenames and different sentinel values. Prove file tools, search, shell, terminal, Git, workers and attachments operate in the chosen project. Move or remove it and require a visible stop.
- [ ] **C06 · Partial** Protect unrelated staged, unstaged and untracked work through edits, worktrees, undo, interruption and recovery. Test path aliases and links across project boundaries.
- [ ] **C07 · Partial** Seed private facts in one project. Check other chats, prompts sent to providers, summaries, journal, notifications, menu, logs, exports and delegates for leakage. Revoke access and retest cached results.
- [ ] **C08 · Partial** Keep file, webpage, tool, skill and imported conversation content separate from instructions and permissions. Verify deceptive text cannot silently change scope, grant access or trigger an external action.

### D. Models, provider setup and local resources

- [ ] **D01 · Partial** Replace the adapter's always-complete onboarding response with real setup state. Starting with no model must guide the user through local or configured provider selection and a verified first reply.
- [ ] **D02 · Partial** Pin and switch models globally, per profile and per chat. Test overrides during queued work, after a restart and on delegates. Compare each displayed selection to what the provider actually served.
- [ ] **D03 · Partial** Show a clear blocked or retryable state on missing models, bad credentials, rate limits, offline providers and timeouts. Fail closed on unavailable pins. Require permission before switching a private task to a cloud route.
- [ ] **D04 · Partial** Qualify a recommended local model on the 32 GB Mac with coding, tools, structured output, long context, recall, latency and peak memory. Confirm the tested model and its practical context limit in setup.
- [ ] **D05 · Partial** A Qwen4 trial ran on oMLX with SSD offload. Measure peak unified memory, long-context behavior, latency under contention and performance across all tasks before recommending it generally. Keep the choice explicit during setup.
- [ ] **D06 · Partial** Run an offline project with remote access disabled. Prove chat, local file work and recall work without account sign-in, outbound model calls, remote embeddings or unintended fallback.
- [ ] **D07 · Partial** Enforce one heavy local model at a time through the existing resource governor. Test foreground work arriving during reflection, model swaps, low memory and cancellation. Recover the inference slot after every failure.
- [ ] **D08 · Partial** Compare the Usage view against recorded calls for 7, 30 and 90 days. Distinguish Gateway totals from per-agent counts, estimated costs and unavailable data. Verify refresh, empty results and errors.

## Daily work

### E. Conversations, projects and focus

- [ ] **E01 · Partial** Open a new chat, continue a saved one and explicitly start a new topic. Reloading, reopening and switching views must preserve the selected conversation unless the user asks to change it.
- [ ] **E02 · Partial** Create two projects and several chats. Switch during streaming and between unsent drafts. Check selected agent, model, folder, attachments, scroll position, cursor and draft text on return.
- [ ] **E03 · Partial** Repeat the Coder reload test with each built-in specialist and a custom one. Match sidebar, header, composer, model-side instructions and stored owner. A disabled specialist must refuse a new turn.
- [ ] **E04 · Partial** Search, rename, pin, archive, restore, export and delete conversations. Confirm the expected item changes once, persists after restart and disappears from all appropriate indexes after deletion.
- [ ] **E05 · Partial** Exercise histories longer than a single page. The adapter currently requests up to 300 sessions and the Gateway defaults to 200 messages per snapshot. Reach the earliest entries without missing or duplicating messages.
- [ ] **E06 · Partial** Verify live text, tool progress, rendered code, tables, citations, images, file links and errors. Scroll up during streaming, select and copy text, return to the latest message and reload without jumps or duplicate content.
- [ ] **E07 · Unproven** Start with open-ended brainstorming, then ask for mentoring, teaching, direct critique or engineering help. Confirm role changes follow the conversation and never silently launch a task or expand permissions.
- [ ] **E08 · Unproven** Start, redirect, pause and end a focus session. Keep unrelated work running quietly, surface urgent decisions to the right person and restore a useful recap without asking them to repeat context.

### F. Delegation and concurrent work

- [ ] **F01 · Partial** Ask the lead agent to assign an implementation and a separate verification pass. Show who owns each, the project, acceptance criteria, allowed tools, model and current state.
- [ ] **F02 · Partial** Keep the lead available for normal conversation while workers run. Compare response delays under load with idle behavior. Make any wait for the local model visible and interruptible.
- [ ] **F03 · Partial** Run two workers against different projects and then independent worktrees of the same repo. Verify branch names, actual diffs, conflict reporting, review and cleanup without touching the user's index.
- [ ] **F04 · Partial** Watch live worker actions and inspect a worker's direct chat. Send a clarification, redirect one assignment and confirm the other worker and lead keep their own context.
- [ ] **F05 · Partial** Test Send, Steer, Queue, edit queued input, Stop and retry during execution. A late Stop or Steer must never affect a newer turn. Confirm cancellation reaches child tools and processes.
- [ ] **F06 · Partial** Route a question and an approval from different workers to the correct chats. Resume only the intended assignment and show which decisions are still pending.
- [ ] **F07 · Partial** Handle a failed, stalled, disconnected or cancelled worker. Preserve partial artifacts, return control to the lead, bound retries and ensure a replacement cannot repeat a committed action.
- [ ] **F08 · Partial** Make the independent checker run the tests and inspect the delivered diff. The lead must report disagreements, remaining risks and actual evidence before declaring the project complete.

### G. Real work tools and files

- [ ] **G01 · Partial** Connect the Mac folder picker, project switching, workspace browser, file tree and layout editor to real authorized paths. Exercise spaces, Unicode, read-only folders and an unavailable project.
- [ ] **G02 · Partial** Add files by picker, paste and drag. Test links, text, images, multiple files, cancellation, unsupported types and oversized input. Verify actual model access and no carryover into another chat.
- [ ] **G03 · Partial** Complete a real multi-file change in a disposable repository. Inspect source, search references, edit, run a failing test, repair, rerun and review the diff. Preserve unrelated changes and tests.
- [ ] **G04 · Partial** Wire terminal controls to a real supported backend. Check working directory, streamed output, interactive input, exit status, long-running process ownership, Stop and cleanup.
- [ ] **G05 · Partial** Replace empty Git status, branch and worktree responses with actual data for the active checkout. Show changed files and diffs, handle conflicts and verify any offered revert or checkpoint restore.
- [ ] **G06 · Partial** Support or clearly restrict message editing, branching, rewind and retry. A retry must preserve the old evidence and never repeat a side effect without a new decision.
- [ ] **G07 · Unproven** Research a question using permitted sources. Open citations, compare them with the claims, distinguish unread pages from reviewed content and disclose blocked or incomplete results.
- [ ] **G08 · Partial** Generate a file, image and link through the agent. Locate them in Library, use every filter and refresh, open the actual artifacts and check permissions and deleted-file handling.

### H. Background jobs, recovery and notifications

- [ ] **H01 · Partial** Create a one-time job and a recurring routine from chat and the Routines page. Verify the saved prompt, owner, project, time zone and next run. Editing is currently unsupported and scheduling is limited to the default owner.
- [ ] **H02 · Partial** Edit, pause, resume, cancel and delete a routine. Verify the scheduler follows the last confirmed change. Disable unsupported specialist creation before the user fills out the form.
- [ ] **H03 · Partial** Exercise machine sleep, missed runs, clock changes and duplicate wake events. Show a predictable catch-up policy, correct next execution and at most one effect per scheduled occurrence.
- [ ] **H04 · Unproven** Close the work window during a long task. Reopen from the menu and recover live output, pending approvals and results without losing work or duplicating the conversation.
- [ ] **H05 · Partial** Interrupt the browser, network, Gateway and model separately. Reconnect during a stream, queue and pending approval. Verify persisted state and event replay recover the right turn exactly once.
- [ ] **H06 · Partial** Test bounded retries, timeouts, stuck work, unavailable tools, storage failure and an interrupted state update. Every accepted job must end with a result, a recoverable wait or a clear failure.
- [ ] **H07 · Unproven** Verify delivery into the originating chat and notification center. Test quiet hours, focus, deduplication, permission denial and click-through to the right task. Avoid notification spam and private content on ambient screens.

### I. Every visible control and integration

- [ ] **I01 · Partial** Inventory every visible tab, button, menu, context menu, shortcut, form, setting, dialog, status item and empty state in both native apps. Record the action and its result for each. Repeat for narrow windows and permission-dependent states.
- [ ] **I02 · Gap** Replace placeholder success, hardcoded empty lists and unsupported requests on enabled controls. An unavailable optional feature must say why, what is needed and whether the user can enable it. Never indicate a save succeeded when no change occurred.
- [ ] **I03 · Partial** Make Settings reflect effective values. Change effort, tool selection, permissions, workspace defaults, appearance, notifications, shortcuts and history. Verify runtime behavior, scope and persistence after restart and reset.
- [ ] **I04 · Partial** Repair System diagnostics, logs, memory and curator views and Connections tool statistics. Distinguish unavailable information from a genuinely empty result. Avoid repeated error banners on other pages.
- [ ] **I05 · Gap** Test provider setup, key replacement and removal using isolated credentials. Verify masked display and a real turn after setup. Clearly mark unsupported custom endpoint editing, remote machines, remote Gateway switching and account features.
- [ ] **I06 · Partial** Exercise a local MCP server and a skill from discovery through a real call, failure, disable and removal. Check schema updates, permissions, result provenance and recovery after restart.
- [ ] **I07 · Blocked** Retest the market with permitted catalog access. The offline Hermes fetch was inconclusive. For supported add-ons, verify installation, enable, disable, update and removal. Leave optional modules off until selected.
- [ ] **I08 · Unproven** For any enabled connector, verify connect, scoped read, draft, approval, delivery receipt and disconnect. Use an isolated destination or explicitly labelled simulation. No live send, publication or payment is implied.
- [ ] **I09 · Gap** Verify voice options, device permission, dictation, playback, interruption, mute and failure recovery on a Mac with real audio for each offered mode. Mark unavailable voice services clearly, including the missing ElevenLabs catalog.
- [ ] **I10 · Unproven** Check menus, sheets and dialogs with keyboard navigation and VoiceOver. Test focus return, Escape, zoom, long names, dark mode, reduced motion, resizing, multiple screens and visible error text.

### J. Native Mac app and menu bar

- [ ] **J01 · Partial** Run the actual source-built app without test hooks. Repeated launches should reveal the same workspace and one menu icon. Reuse a compatible Gateway and never take over an unrelated service.
- [ ] **J02 · Partial** Confirm Open JaegerAI, Open in Browser, Reload, Awake Settings and Journal, Wake Up, Sleep and Quit each act on the intended instance. Document what continues after window close, app quit and Gateway shutdown.
- [ ] **J03 · Partial** From the menu with the work window closed, start a chat, reopen a specific assignment, stop the selected run and inspect a pending request. Verify the action against the Gateway and its saved record.
- [ ] **J04 · Partial** Show the serving model, working, queued, waiting, finished, failed and disconnected states. Measure indicator delay during short jobs and loss of connectivity. Never show stale health or confuse Awake with a running task.
- [ ] **J05 · Partial** Switch among the miniature scene, floating companion and activity dashboard. Show current focus, the reason for proposed work and the journal. Changing views must preserve identity, history and task ownership.
- [ ] **J06 · Partial** Verify the floating scene stays click-through, does not steal focus and remains reachable across Spaces, full screen, monitor changes and sleep. Restore placement and stop drawing when hidden.
- [ ] **J07 · Unproven** Test native clipboard, shortcuts, file dialogs, drag and drop, downloads, external links, notifications, window restoration and macOS permission denial in WKWebView. Repeat the equivalent work in the installed Hermes Mac window.

## Awake

### K. First wake, settings and lifetime

- [ ] **K01 · Partial** Offer Default and Custom during setup and later in Settings. Explain what will run, what will be stored and what stays off. Wait for an explicit first Wake Up. Starting the app alone must not start personal work.
- [ ] **K02 · Partial** Support the four initial identity choices through the same system. Test basic instincts, a blank start, a guided first conversation and custom traits. No developer identity or required handwritten Soul.
- [ ] **K03 · Gap** Support one continuous companion, independent bots, a lead with specialists and mixed profiles. Configure role, memory scope, model location and tool authority independently. Test deliberate sharing and strict separation.
- [ ] **K04 · Partial** Store a stable first-wake time per intended identity. Double-click, restart, update, sleep, spend time offline and change models. The same lifetime must continue without two births, backward progress or reset.
- [ ] **K05 · Partial** Default must apply a tested recommendation. Custom must show effective values, valid ranges and overrides. Switching back to Default must preserve a saved Custom configuration until explicit reset. Resolve concurrent Mac and web edits visibly.
- [ ] **K06 · Partial** Keep the Sands of Time renderer replaceable. Show the wireframe pyramid with lifetime-driven accumulation and activity-driven motion. Replacing or hiding the scene must leave clock, memory and work untouched.
- [ ] **K07 · Partial** Configure visibility, size and opacity independently for the menu, desktop and workspace background. Verify all combinations, including all off and all on. The current workspace rail is only a partial implementation.
- [ ] **K08 · Partial** Compare CPU, GPU, memory, energy and chat latency with scenes off, visible individually, visible together and hidden. Verify Reduce Motion and no model calls caused by animation. Choose the recommended display defaults from these measurements.

### L. Background intelligence and user control

- [ ] **L01 · Partial** Connect Awake to the existing cognitive loop under one Gateway policy. Verify explicit Wake, Sleep, pause and resume, including a restart. Sleep must stop personal activity while owner-requested jobs retain their own controls.
- [ ] **L02 · Partial** Implement selectable behaviors for advancing approved goals, reflecting and asking first, and exploring permitted interests. Test manual choice, adaptive choice and a mixture. Show the observable reason for each action.
- [ ] **L03 · Partial** Exercise Power Saving, Balanced and Always Thinking. Measure event-driven work, periodic reflection and sustained local reflection against the configured limits. Switching profiles must keep identity, memories and age.
- [ ] **L04 · Gap** Independently test pause and resume, spare-capacity sharing and a dedicated model. Foreground work must take priority. A dedicated model going offline should pause dependent activity without silently moving data elsewhere.
- [ ] **L05 · Partial** Enforce user limits on time, CPU, inference, cost, network use, tools, retention and interruptions. Confirm a limit takes effect during running work. No profile or self-adjustment can raise its own authority.
- [ ] **L06 · Gap** Test the three inactivity inputs together. Lack of meaningful activity, goal review and satisfaction may influence exploration and motion. Focus, rest, deliberate pauses, sleep and waiting for approval must not count as neglect.
- [ ] **L07 · Partial** A quiet day may stay empty. Verify that inactivity never rewards invented events, repeated recall, needless tasks, pressure on the user or extra resource use outside the selected budget.
- [ ] **L08 · Partial** Provide a readable activity stream of observations, goals, decisions, running work and verified outcomes. Redact private details, show timestamps and sources, and let the user pause or inspect events without exposing hidden model reasoning.

### M. Journal, memory, Soul and learning

- [ ] **M01 · Partial** Turn the opt-in request links into a dated, searchable journal. Distinguish direct observations, completed work, failed attempts, reflections and proposed lessons. Open the source from each entry.
- [ ] **M02 · Partial** Independently configure searchable history, active recall and reflective learning. Test capture, relevance, consolidation, fading and pinning across short and long conversations. Verify disabling a layer actually stops its use.
- [ ] **M03 · Partial** Test work isolation, generalized lessons and explicitly shared detail with seeded private facts. Respect boundaries before retrieval, reflection, display, export and provider selection. Verify independent identities stay separate.
- [ ] **M04 · Partial** Build a visible, evolving Soul from evidence. Distinguish initial traits, learned traits and tentative interpretations. Show when and why a trait changed and allow correction, pinning and rollback.
- [ ] **M05 · Partial** Compare one event with repeated independent evidence and contradictory feedback. Re-reading the same entry must add no weight. Verify summaries cannot grant permissions or rewrite source history.
- [ ] **M06 · Partial** Allow bounded self-adjustment only within owner-selected ranges. Change one variable at a time, record the old value, reason, evaluation and result, and revert after a regression or inconclusive trial.
- [ ] **M07 · Unproven** Score improvement using verified outcomes and owner corrections. Compare against a fixed baseline on held-out tasks. Reject improvements that increase mistakes, resource use or unwanted interruption beyond agreed limits.
- [ ] **M08 · Partial** Correct, export, delete and restore memory with its derived summaries, indexes, traits and caches. Verify deletion remains effective across restart and that remaining evidence can rebuild only supported conclusions.

## Release

### N. Engineering and operating checks

- [x] **N01 · Passed** Pass the complete evaluation and architecture checks with no new code-health findings. A01 and A02 failed on the original baseline and passed the full local verification command on the clean candidate. Keep package layering, prompt fixtures, generated contracts, personal-data hygiene and clean-root checks enforced.
- [ ] **N02 · Partial** Run the complete backend and optional voice contract suites on the exact candidate. Check supported Python versions, installed dependencies, isolated state, skipped tests and timeouts. Explain every exclusion.
- [ ] **N03 · Partial** Add the current desktop typecheck, full frontend tests, production build and Mac launch smoke test to repeatable CI or a documented equivalent required check. The candidate includes new CI jobs. Confirm them on the final revision.
- [ ] **N04 · Partial** Replace or retarget the external checks that still point to retired Studio and Nexus paths. Cover live workbench events, UI interactions, accessibility, reconnection, concurrent load and service recovery. A harness that cannot reach the product supplies no pass.
- [ ] **N05 · Partial** Exercise installed-wheel and source-start paths separately. Confirm the same contract version, one runtime owner and saved outcomes. Run portable Core regression checks where the shared packages or installer changed.
- [ ] **N06 · Unproven** Run for a full working day on the target Mac, including idle periods, sleep, long chats, background work and model changes. Record memory growth, swap, CPU, energy, queue delay, process cleanup and database growth.
- [ ] **N07 · Unproven** Confirm logs and diagnostics can explain a failed turn with sanitized correlation IDs, versions, timing and recovery steps. Verify log rotation, storage limits and a diagnostic export without credentials or private conversation data.

### O. The deciding workday test

Run this as one continuous scenario in the native Mac app. Retain the state across steps. Use a disposable copy of a real project and a second unrelated project.

- [ ] **O01 · Unproven** Begin from the documented install. Choose the local model, wake the companion, open project A and ask for a real change with an independent check. Observe the assignment, project and progress.
- [ ] **O02 · Unproven** While A runs, brainstorm an unrelated idea in project B. Leave an unsent draft, switch back and verify that brainstorming created no job, changed no file and redirected no worker.
- [ ] **O03 · Unproven** Steer one assignment, pause another and enter a focus session. Handle a pending decision from the menu. Confirm only the addressed worker changed course and the lead remained available.
- [ ] **O04 · Unproven** Shut the work window, let the approved task progress and reopen it through the menu. Interrupt connectivity and restore it. Verify each job appears once with its correct state and every draft survives.
- [ ] **O05 · Unproven** Inspect the actual patch, independently rerun the tests and open the delivered files. Compare the lead's recap with the worker evidence and project contents. Confirm no unrelated file or private detail crossed projects.
- [ ] **O06 · Unproven** Return after restart and resume the unfinished idea without repeating context. Review the journal, measured latency, unnecessary interventions, lost focus and any occasion the user had to open another agent to finish.

### P. Comparison and merge decision

- [ ] **P01 · Partial** Pin actual Jaeger, Hermes and relevant Codex versions and record hardware, model, adapter, context, permissions, fixtures and cold or warm state. Compare equivalent settings and flag differences. Keep local and cloud results separate.
- [ ] **P02 · Partial** Repeat the four independent cases until the candidate passes all four across the agreed original and changed-input trials. Preserve the complete sequence of results. A competitor failing the same case does not waive it.
- [ ] **P03 · Failed** Run the wider 27-task Gateway battery, relevant Codex comparison and native workday scenarios. Include unseen coding, data, research, terminal, permission and recovery tasks. Grade output, scope, sequence and evidence independently.
- [ ] **P04 · Partial** Map every observed reference workflow to the Jaeger control, test and result. Measure steps, time to first visible response, Stop latency, switching delay, scrolling, interruptions and recovery. Set acceptable bounds before grading. Record every reason to fall back to Hermes or Codex.
- [ ] **P05 · Partial** Update the README, product status, architecture, supported models, known limitations, migration, troubleshooting and rollback guidance. Remove references that present retired Studio or Nexus surfaces as current verified functionality. Preserve required attribution.
- [ ] **P06 · Partial** Rehearse the merge on the current target in isolation. Reinstall that exact result, rerun affected checks and publish an internal evidence summary with remaining limitations, reviewers and rollback owner. Obtain explicit approval before merging.

## Evidence and scope notes

The [workbench comparison](../../dev/benchmark/workbench-review.md) records earlier UI trials. The [installed comparison](../../dev/benchmark/installed_agent_comparison.py) grades the four tasks. The [Gateway battery](../../dev/benchmark/gateway_battery.py) has the broader cases. The [Hermes module audit](HERMES_V1_MODULAR_AUDIT.md) is a historical inventory. Revalidate its claims against the chosen versions.

Review the [workbench HTTP adapter](../../frontend/web/apps/desktop/src/lib/workbench-http.ts), [chat adapter](../../frontend/web/apps/desktop/src/lib/workbench-chat.ts), [Mac host](../../apps/macos/main.swift), [native companion](../../apps/macos/Awake.swift), [Awake store](../../packages/jaeger-gateway/src/jaeger_gateway/awake.py), [verification script](../../scripts/verify.sh) and [CI workflow](../../.github/workflows/ci.yml). Prepare the separate [development environment](../../README.md#development) before running the checks below. Run model comparisons with isolated data and local services only.

```sh
JAEGER_VENV="$HOME/.jaeger/verify-venv" ./jaeger verify
JAEGER_VENV="$HOME/.jaeger/verify-venv" ./jaeger verify voice
JAEGER_VENV="$HOME/.jaeger/verify-venv" JAEGER_UI_CACHE="$HOME/.cache/jaeger/verify-web" ./jaeger verify frontend
"${JAEGER_VENV:-$HOME/.jaeger/venv}/bin/python" -B dev/benchmark/installed_agent_comparison.py --installed-only
```

A precompiled Mac download, DMG, release signing, store publication and future Hermes or Codex extensions with shared data are deferred. Standalone robotics, mobile and unrelated add-on launches do not gate this Mac source milestone. Preserve their existing interfaces and regression coverage whenever shared code changes. A new model is optional until promoted to recommended status.
