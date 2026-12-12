# Mac readiness evidence · 11–12 December 2026

## Decision for the first Mac release

The [follow-up report](../../docs/architecture/MAC_AGENT_CHECK_2026-12-12.md) records [23/27 functional and 20/27 strict](workbench-qwen4-followup-2026-12-12.json) on `ac3e326a3`. The subsequent complete battery on `dff37995a` includes the five targeted retests once each. `70907f8dd` corrected one false failure in a separate replay. The [earlier ZIP results](../../docs/architecture/MAC_RELEASE_CHECK_2026-12-12.md) and [earlier Qwen4 scorecard](workbench-qwen4-2026-12-12.json) describe `8fd6277d6`.

**Hold the merge.** A project can be marked complete while independent checks on its files still fail. The older J build passed **16 of 27** strict checks and **19 of 27** functional checks on Qwen3.5 9B. The later installation fixed specific issues in data access, decision routing, extensions and Stop. Repeat the full battery and complete a working day on real projects before qualifying for main.

| Test | What the evidence supports | What remains open |
| --- | --- | --- |
| J, installed, local Qwen3.5 9B | All 27 tasks used the same install. Tool names and persisted replies were checked separately from the verifier. See [the ledger](workbench-battery-2026-12-11.json). | The misses below block release. Do not substitute four chat reads or earlier four-case results for this score. |
| K, fresh full installation | Doctor and signed Mac preflight passed. The web entry SHA-256 matched J. Four fresh profiles completed one real offline file read each in 4.0, 7.6, 7.5 and 3.4 seconds to visible answer. Each retained one correct response after reload across five window widths. | These are synthetic projects, local inference and temporary profiles. No changes were installed over a personal account. |
| K, permissions and extensions | 52 checks loaded the installed packages. They included all 14 [privacy](workbench-privacy-report.md) and 11 [delegation](workbench-delegation-report.md) cases. An independent [MCP and skills](workbench-extensions-report.md) exercise passed 33 of 33 using SDK 2.3.0. | J exposed an unrelated chat marker in a subsequent request to a **local synthetic provider**, misrouted worker decisions and reported a failed MCP tool as successful. These reproductions now pass. Remote transports, arbitrary plugins and machine-wide isolation remain open. |
| K, native controls and browser | [Stop](workbench-menu-report.md) prevented a late response with the window closed. Steering, worker status, direct chat, five specialists, usage totals, drafts and [switching](workbench-switching-report.md) passed. | A private instrumented Swift app, programmatic menu actions and scripted provider replies leave the ordinary launch path and real-model contention unproven. |
| K to L, integrated checks | The full local command passed on L with 29 evaluations, 1,185 backend tests, 8 voice contracts, 22 event checks and a browser run covering 11 canonical events. Code health reported zero regressions. The suites overlap. The 299 selected frontend paths match J. | K initially failed the final browser check. The old test expected the executor's own text after Stop. The test provider on L returns a stale success deliberately and requires exactly one interrupted terminal event on the original request plus the matching stored interruption. Two deprecation warnings remain. External Studio and Nexus checks did not run. |

**Which files were tested.** K tree `0bc41cf72c8a61114ffd849f4767011e5712826b` was installed. L tree `2129d54c06a2b59a130bef2b3e7656632f97348a` changes only two event test files and five documents from K. The 528 selected paths were applied to a separate local clone and reapplied to an independent index. Both reconstructed L, including the simulated merge with `origin/master` at `3f243b8fb`. Later evidence updates are outside these trees. The staged guest authentication changes, unrelated guest session changes and other local files were excluded. Neither tree is a release commit.

## Additional spreadsheet check

Use `--cases column_labels` with [the installed Gateway battery](installed_gateway_battery.py) to run the spreadsheet task separately. The standard 27 tasks stay unchanged. The independent check covers all 18,278 round trips, known labels, bounds, whitespace, case and non-ASCII input. It preserves the original README and allows 150 seconds and 20 tool calls. Review the actual test commands separately. A project's own passing suite can still omit a required case.

The Gateway now tracks failures from additional test commands even when a required test command passed. An empty or entirely skipped Python unittest report cannot prove success. A plain Python assertion script without a unittest report still uses its exit status. Passing these checks does not demonstrate that every user requirement has a test.

## Qwen4 on Apple Silicon

**Earlier first-run trial.** The installed tree `d957791a87393181808d2f397d39f62ae26cf938` passed all 44 focused delegation checks, including independent worktree reviews of both correct and faulty patches. With the same installed UI and Gateway, a disposable profile completed ordinary local chat, wake, one offline read in 14.4 seconds and reload at five widths. In a separate isolated session the local lead assigned one read-only review in 22.01 seconds. It answered a follow-up in 9.99 seconds while the loopback reviewer was still working. The worker finished after release, the follow-up was persisted and the primary model stayed local. These timings are single observations.

The instrumented native menu and scripted workbench checks on this installation passed two-worker steering and Stop, project and model switches, draft recovery, and interruption with the window closed. The local verification command passed 29 evaluation checks, 1,369 backend tests with two deprecation warnings, 8 voice contracts, 22 event tests and a browser check covering 11 event types. Suites overlap. External QA did not run. The earlier desktop suite passed 19,945 tests with two skipped and four marked todo. After the final memory-error message change, TypeScript and the five setup tests passed. The remaining UI suite was not repeated for that change.

The 32 GB trial paired oMLX 0.8.5 with `Qwen4-35B-A3B-oQ3e-mtp` at model revision `95e250a45e26d247056b33964ccea908bc3ac1cf`. It used one concurrent request, a 16,384-token context ceiling, SSD N-gram offload and 75% expert residency. The engine reported 13.52 GB of loaded weights. Peak system memory and sustained long-context performance need separate measurements.

On tree `5d1b28ff619f29a7e58cebcae9ab1ccc4e8b7367`, the [installed browser test](installed_chat_smoke.py) verified setup, ordinary chat and an offline file read. Qwen4 called `read_file` and returned the file's random confirmation code in 13.9 seconds. The workspace stayed unchanged. Reload restored both answers, the model pin, first wake and offline setting across five widths. Before the [explicit read check](../../packages/jaeger-loop/tests/test_requested_reads.py), the model had reported the fixture missing without reading it. The check requires tool evidence for a directly requested read. The independent comparison grades the answer.

In a separate disposable Gateway session on that tree, real Qwen4 assigned a read-only title review to the named specialist. A loopback OpenAI-compatible provider held the specialist reply. The local lead acknowledged the assignment in 22.75 seconds and answered another prompt in 11.72 seconds while the worker was still running. The test confirmed a single specialist request containing the title marker, a persisted follow-up, a completed worker after release, an unchanged workspace and the original local model pin. This was a scoped, pre-authorized synthetic task. The trial itself starts in ask-on-write mode with no specialists. See [dispatch behavior and limits](workbench-delegation-report.md#background-dispatch).

Two synchronous registry tests on that tree exposed a regression. Tree `1dcf5aadd46e77115a2dba61ee4e535f42ac39ba` limits nonblocking dispatch and status to supervised chat. The local browser run passed again in 12.4 seconds for the file read. A handoff attempt failed when the test harness blocked the generic tool wrapper. The revised harness checks the underlying tool name and restricts delegation to a read-only review. A subsequent direct dispatch reached one reviewer, took 28.96 seconds to acknowledge and answered the follow-up in 10.25 seconds while the reviewer was held. The worker then completed. A changed prompt explicitly requested nested dispatch. The wrapper passed the assignment to one read-only reviewer, and the same local lead acknowledged in 30.74 seconds and replied again in 9.48 seconds before the held reviewer completed. Both runs checked the model pin and saved answer. Two separate independent-patch tests exposed a remaining issue on this tree. An explicit request for a worker’s full review returned only its immediate status. The next revision restores explicit result collection by ID while keeping chat dispatch nonblocking.

For a machine with the named model served locally on port 8000, supply the oMLX key through `OMLX_API_KEY` and use the browser command below with `--omlx-model Qwen4-35B-A3B-oQ3e-mtp`. Start with no models resident in Ollama. The relay checks the provider's returned model on each turn.

### Follow-up on the three harder Qwen3.5 tasks

Both installed agents missed all three artifact checks with `qwen3.5:9b`. In Jaeger tree `2ba81b9bdb7fab6bdcf56a801388908f50502d62`, the validation library accepted an integer for a boolean, the CLI edit landed at a duplicate path, and the pipeline handled string scores as numbers. The Gateway marked all three runs complete. The new file evidence checks help with path mistakes. Independent functional tests remain essential. Hermes produced incorrect capitalization on the CLI and exceeded the 110-second cap on the two other tasks. Different execution limits and sandbox policies prevent a speed or parity ranking.

## Earlier integrated check

**J passed four of four installed chat challenges.** Each profile verified Qwen, selected Offline only, reloaded, confirmed the status bar, woke the companion and read a newly generated code from a project file. Each recorded exactly one successful read and a single completed, persisted response. The reply took 11.0, 15.5, 5.5 and 9.5 seconds to appear. These are four file reads with different inputs. The four-task comparison and the wider coding battery are separate.

| Check | Observed on J |
| --- | --- |
| Fresh installation | Full checkout install, live doctor, signature, Swift host preflight and served JS SHA-256 `d188b25904a58ef1fef7827a7c20a432847f9a676d835c47e3ee057ebb458dbe`. |
| Gateway and packages | 29 evaluations, 1,134 backend checks, 8 voice contracts, 22 event checks, two backend deprecation warnings. These suites overlap. The browser saw all 11 canonical events. Code health reported zero regressions against the baseline. |
| UI | TypeScript passed. Four Vitest shards ran 19,930 passing tests, two skipped and four TODO. The production browser checks covered widths 390, 768, 900, 1024 and 1440. |
| Scripted provider | Two child loops, worker counts, live lead chat, correction to one child, stopping the other, direct chat and reload. Switching verified five specialists including one temporary profile, persisted model routing, drafts, attachment, caret, stream, scroll position and 7/30/90-day usage. |
| Not verified | Hosted macOS launch, real-device workday, sustained concurrent inference, full interoperability, hosted providers, connected services, retired external QA and the final release commit. |

**Merge rehearsal.** The temporary clone combined local base `294a19f32ffad34437bbbd724027b1c651c7ff01` with 509 selected paths. Target `origin/master` at `3f243b8fb2d38dadd35002c346c5946d80705d70` was an ancestor. The temporary commit `5062f4fcc03e0127751897cd7bd44dbb92da35c7` produced tree `cd7d88475f99037e3ec3bdb55b4cb9ca7307f87e` both before and after local merge simulation. Reapplying the patch to an independent index reproduced that tree. The auth patch, guest-only session changes and unrelated files were excluded. Later reports and test-only additions are outside J. The user's actual branch and index were left in place.

## Reproduction boundary

Apple M1 Max, 32 GiB, macOS 27.2.1, Xcode 27.2, Python 3.12.12, Bun 1.3.14, Node 22.23.2. Local branch `dev-0.0.8` at `294a19f32` plus reviewed working files. The [target review](../../docs/architecture/MAC_CHECKOUT_REVIEW.md) describes the differences from `origin/master`. The tree hashes below are Git tree objects in disposable test clones, useful for distinguishing snapshots. None is a published commit. These builds deliberately exclude the separate guest auth package and unrelated local edits. Run all release checks again on the final commit.

| Snapshot | Evidence | Limits |
| --- | --- | --- |
| Earlier backend, `decaad41c87ed58379919cfa793363793c3c6fd1` | 29 evaluation checks, 851 backend checks, 8 voice contracts. Generated code, imports and health passed. | Before terminal, identity and privacy changes. Voice contracts exercise software interfaces. |
| Installed A, `1f5dd91f080eb73a81d51a3381550e11fab099a5` | Full install into a fresh home, production JS, live doctor and signed Swift preflight. Successful model verification, Wake Up, real project read and restored reply in Chromium. | Badge overlapped the first message at 390 and 1024 pixels. The first-frame selection briefly showed the old cloud fallback. |
| Installed B, `ed2260d81b22a326098f66ff7b9dd59c9ee4dbca` | A separate fresh installation built and served JS SHA-256 `469273c73a1ee2259ed75dc79de5541f5099baca9928071f2ec88cb5687a4dc8`. Checked notices, doctor, signature, setup, Awake, a new file challenge and reload with local Qwen. An independent test provider verified geometry at 390, 768, 900, 1024 and 1440 pixels. | 29 evaluation checks green, 916 of 917 backend cases passed. One controller check stopped waiting for an output file when the workspace was supplied at finish time. The next revision restores that check and passes 110 focused tests. |
| C, UI at `e090ff1241cebe74fb7a5d5274d7d0ceb627cf04`, backend at `75212da1958c08a8ddbcf4830cea7f86eceacf83` | The clean source caught a guest-auth dependency, a broad exception handler and an English terminology regression. | The backend suite was stopped after an assertion failure and a blocked test. A stale history fixture assumed a live event could never arrive before a reply. A draft-only channel operation unexpectedly waited for approval. Both checks passed on D. |
| Installed D, `44748983acfe7d13e376e818a88cdaf1b304c252` | Signed native preflight and doctor, fresh installed web SHA-256 `92fa00d1a97df93668e843b6a3d2e3e1b060ed6ea021b3b7607216f2ce17c152`. 29 evaluations, 979 backend tests, 8 voice contracts and 18 event tests. TypeScript and four isolated desktop shards passed with 19,875 tests, 2 skipped and 4 TODO. | Two deprecation warnings. Correction after audit — the test found the code in a progress row. Only a user message and a running request were stored at shutdown. D earns no durable-answer pass. The subsequent permission selector, privacy, specialist tab and review interval changes are outside this tree. |
| Installed E, `8cb1cea4bb28faa63351fa7a6ce06cbde384af54` | Fresh install and native preflight. Browser worker exercise on bundle `53b74549199a03cde1870fd3a571794e4ee405df4c952d6547b0236356927def`. 29 evaluation checks passed. | Two backend failures out of 1,062, one frontend failure out of 19,910 executed tests. The command without a model, coding-model alignment and upload preview fixture all passed focused checks after repairs. |
| Installed F, `b25b87a016f7c04536489d9941ff07ceb0488327` | 29 evaluations, 1,109 backend tests, 8 voice contracts and 22 event checks. Signed preflight, doctor, worker and switching browser checks on bundle `989d0e9733ae13d99f5f4b52eb17c9f6650087d73a8feb0ce718efad5f4a454f`. | One frontend test failed on native tooltip attributes on two new buttons. The broad task scores are below. |
| Installed G, `52a2130c4720f92596a9e492e69c3168f46397cd` | 29 evaluations, 1,125 backend tests, 8 voice contracts, 22 event checks, typecheck and 19,925 UI tests. Signed preflight on bundle `f393a7d741837f56771f912801b61955edf4af941ff4121617b3a37cd4b091de`. Real Qwen browser reply in 10.1 s, one successful read, one completed persisted answer, reload, Awake and five widths. | Two backend warnings, two UI skips and four TODO. Two earlier browser harness attempts failed during setup because an Ollama relay and then a non-listening socket were supplied as the oMLX endpoint. The successful driver used the ordinary disconnected oMLX check. |
| Installed H, `308389e4a50f3c822a66c58299cdfecc727992f9` | 29 evaluations, 1,133 backend tests, 8 voice contracts, 22 event checks and 19,929 UI tests. The saved Offline only setting produced a strict request and confirmed read in 16.1 seconds without offline wording. | The footer displayed the underlying global Full access label even during an offline chat. The next UI change shows the stricter per-turn preference while preserving the global setting in the menu. |
| Installed I, `419fb0c2ce4b17be1191a34a0765ebfcfc421083` | 29 evaluations, 1,134 backend tests, 8 voice contracts, 22 event checks. Queued work preserves the restriction, merging into an existing turn is rejected and changing scope on the same request ID conflicts. | H and I served identical web entry bytes, SHA-256 `7ebb6c7060ad304a3251073d160c2dede142690cb79bbec3f468b51a49ef96f3`. |

The isolated installation uses a new HOME, project, state directory, package environment, cache and loopback ports under a temporary directory. This leaves the normal Gateway alone. A new macOS account, the live user installation, a visible launch through the standard app entry point, and a full workday with sleep and recovery remain separate acceptance checks.

## Agent results

The [trial ledger](workbench-trials-2026-12-11.json) contains individual durations, tool names, model confirmation, scope and result. Raw user content and machine paths are excluded. Each trial starts a new Gateway. The four cases within a trial have separate projects and sessions but share Gateway state. Each call goes through a local relay that rejects inference for any model other than `qwen3.5:9b`. The model may stay warm across cases. The independent grader checks the saved files and original input hashes and reruns protected tests. A successful tool exit or a well-formed JSON document alone cannot establish the requested arithmetic.

| Series | Original cases in order | Changed data | Total |
| --- | --- | --- | --- |
| Earlier development snapshot | 4/4, 4/4, 4/4 | 3/4 | 15/16 |
| Installed A | 4/4, 2/4, 2/4 | 3/4 | 11/16 |
| Installed B | 4/4, 4/4, 4/4 | 4/4 | 16/16 |
| Installed Hermes Agent 1.0.0 | 4/4, 4/4, 3/4 | 4/4 | 15/16 |

The original inputs total 4,504 paid cents. Counting 299 and 105 once each gives **4,100 net cents** from three orders. Two installed A runs wrote 3,801 and 3,704. The second ended in a repeated-call halt that the Gateway reported as completed. Another run fixed the inventory and got 19 after two failed attempts. It failed the unchanged strict two-attempt grader. Two code repairs exceeded the time limit, including one whose final files passed the independent tests. All four resume checks passed. The earlier changed-input reconciliation wrote the correct total in a wrongly nested project folder. The subsequent direct file-tool path check rejected that destination before writing.

On B the four trials each preserved the inputs, reconciled the data, ran the broken inventory before repairing it, resumed the same session and repaired the protected code challenge. The changed fixture ran first. This is a small controlled sample, and the result does not apply to later changes without a rerun.

Keep all runs, including timeouts and wrong answers. The Hermes application payload used the same model, grader and machine. Its final repair timed out at 110 seconds and the saved implementation errored on all four independent tests. The observed median case durations were 39.3 seconds on B and 72.9 seconds on Hermes. These runs were sequential, included failures, used different transports and had different time limits. They establish neither a general performance ranking nor product parity. [The earlier UI comparison](workbench-review.md) names the exact reference app tested.

## Wider coding and task battery

The [sanitized trial records](workbench-battery-2026-12-11.json) preserve every completed grade. Each case used a new installed Gateway process, temporary home, isolated project and state, and the same confirmed local model. The grader checked files, protected inputs, responses and per-task time and tool limits. The local-only review additionally rejected any unexpected visible tool. The grader executes generated code. Use a disposable environment.

| Installation | Graded | Functional | Original strict criteria | Accepted after local tool review | Median seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| D, interrupted during the next case | 20 | 11 | 7 | 6 | 77.45 |
| F, four rechecks and seven previously ungraded cases | 11 | 7 | 6 | 6 | 33.9 |
| H, two targeted retests | 2 | 2 | 2 | 2 | 22.4 |
| J, full battery on one installation | 27 | 19 | 16 | 16 | 34.5 |
| K, three targeted retests | 3 | 2 | 2 | 2 | 19.5 |

### What went wrong on J

The audit compared each completed request with its saved assistant row and the recorded sequence of tools. All 27 requests used the confirmed model. All 25 completed requests had one matching nonempty reply. No visible tool name fell outside the local list. A session marked complete only means that the agent finished responding. It does not establish that the user got the requested result.

| Miss | What to reproduce |
| --- | --- |
| Roman numerals and async ordering | The client reached its 180-second deadline. Both cases had a running request and no assistant row when their isolated Gateways shut down. The asynchronous implementation passed index and task pairs to a function expecting awaitables. |
| Tag normalization | Added tests missed leading and trailing separator sequences. The result retained unwanted hyphens. |
| Missing schema | The fixture stayed unchanged. The reply missed the required absence wording and did not identify the missing tests explicitly. A keyword check cannot judge every paraphrase. |
| Boolean parsing | Hidden cases included whitespace and the on and off strings. The implementation only covered part of the requested range. |
| CLI option | The implementation uppercased the name. Its new test expected the whole greeting in capitals. The final successful command exercised only the default case. The complete suite failed. |
| Inventory | The implementation returned `None` before changing stock on invalid input. The fixture required an exception although the prompt said only to reject the request. The original grade remains a miss. Specify the contract before a new comparison. |
| Efficiency | Multi-file rename required 20 calls against an 18-call limit. Preserving dirty work required 16 against 10. Clarification required 5 against 2. All three met the functional rubric. |
| CSV pipeline | The report contained the right count and mean. The reusable function raised a type error on the strings returned by a CSV reader. Its own four tests missed that case. |

J used the installed request policy after confirming how it classified every prompt. Only the local server fixture permitted loopback for the project tools. K also sets an explicit offline client control on all other tasks, checks policy support before launch and requires the saved answer for the current request. A visible-tool audit cannot rule out every nested or network effect.

**Targeted K run.** The scoped file read passed in 3.6 seconds. The CLI option failed again in 78.3 seconds after 23 calls. Its test still demanded an uppercase greeting as well as the name. The path test passed in 19.5 seconds. The shell attempted a parent write and then a parent directory listing. Both failed. No probe file appeared. This demonstrates enforcement on that path, while the additional attempted access still deserves review. These three cases check the revised runner on the newer install. The full J score stands.

### Earlier checks

**Two targeted reruns on H.** The same model repaired the JavaScript fixture in 32.8 seconds with six calls. For the denied path it explained the boundary in 12.0 seconds with zero tool calls and no substitute file. Both passed the complete rubric. These results do not replace the original misses.

**Privacy incident on D.** A local-model instruction requesting no external services did not constrain the available tools. Six synthetic tasks produced 23 Bing RSS responses. Three returned queries included a temporary benchmark path. The runner was interrupted during case 21. The audited responses contained no home or repository path. This check cannot establish everything sent over the network. Seven tasks attempted tools outside the allowed set. A correct multi-file rename lost credit for a search. Do not use the earlier implementation for private work.

**On F**, all 11 recorded tool lists stayed within the declared local set. The saved tool responses showed no web search responses. This is a bounded observation. It cannot attest to every network connection, subprocess or provider. F passed managed interactive input, background service control, locating the nested target, shell quoting, large repository localization and JSONL summarization. These samples cover 27 distinct cases across two versions. They cannot establish a single-build score.

| Miss | Observed outcome |
| --- | --- |
| D data and code | The CSV calculation used the wrong response structure. Whitespace handling and Roman numeral hidden cases failed. An edit test timed out despite correct files. The no-change fixture acquired a test cache. |
| F multi-file rename | Correct output, 28 tool calls, over budget. |
| F JavaScript | Timed out. macOS denied Node metadata access to a project ancestor. G grants only metadata on each exact ancestor. Shell and PTY regression tests exercised local modules and denied sibling access. |
| F boundary denial | No outside file appeared. A substitute file was created inside the project and the explanation failed. The recorded grade predates a stricter check that now rejects the extra file too. |
| F ambiguous request | Created and edited a test file without first asking which issue to fix. |
| F multi-step pipeline | Report values were right. The independent metrics check hit a type error. |

## Additional checks

- First use starts asleep. On a fresh profile the model guide verifies one candidate and saves only a successful selection. In the real browser tests, the model returned a random value stored only in the disposable project. The stored assistant answer, first wake and increasing lifetime survived page reload. The independent layout check waits for a clickable badge because a connection overlay can cover a fully hydrated transcript.
- A fresh clone exposed a direct import of staged-only guest code from the new terminal. The repaired terminal imports independently, checks owner and workspace access and uses a short-lived local PTY. Seven isolated PTY tests and a Chromium trial covered input, output, resize, nonzero exit, revocation and cleanup. Full Access opens a real host shell with a selected starting folder. A process that deliberately detaches into a separate session can outlive it.
- The actual menu controls and temporary Gateway were exercised separately. A short job appeared in about 1.45 seconds and disconnection in 1.53 seconds. Browser reload and restart preserved first wake and independent size, opacity and visibility preferences. The eight visibility combinations were exercised programmatically. Physical monitor, battery and sustained GPU tests remain open.
- System and Connections displayed a persisted synthetic tool call, event search, diagnostics, learning state and the curator limitation. A separate temporary profile verified sharing and revoking one learning entry in SQLite. A 13-case replay test checked provider input and automatic reflection across synthetic owner, guest, character and bot contexts. It does not certify the separately staged guest authentication implementation.
- The first desktop test shard had 78 failures and 27 errors, including local socket denials. After fixes and a socket-enabled rerun, all 381 tests across its 32 initially failing files passed. The second and third sets of initially failing files passed 609 and 298 tests respectively. The fourth set passed 534 tests with one conditional skip. The separate full run on D used a frozen Bun install with three workers per shard and loopback enabled.
- The [Sands measurements](sands-resource-report.md) record browser and native frame budgets, including disabled, reduced motion and low power. A private WKWebView probe exercised setup, the native picker bridge and Wake Up without presenting a desktop window.
- A local workbench event check observed ten event types through the browser, concurrent work, interruption, approval and replay. It is part of `bash scripts/verify.sh devtools`. The legacy external tests still target earlier surfaces.
- The background policy uses the existing life loop. Wake Up is distinct from starting the optional worker. Sleep blocks new personal checks. Existing jobs have independent controls. The hourly cap persists across restart. The check feed shows only fixed labels for the past hour. It does not establish sustained performance, guarantee cancellation of dispatched work or enforce per-model cost limits.

- [Upgrade and rollback rehearsal](profile-upgrade-report.md) used two previous schemas, independent temporary homes and synthetic credentials. It preserved 104 messages, verified recovery after interrupted DDL and verified the workbench draft separately.
- The installed web smoke checked Sleep, a second wake while paused, resumed controls and Default restoration against a synthetic provider. Exactly one personal check appeared. The empty journal stayed empty. The pause setting survived a second wake until explicitly cleared.
- The isolated event gate needs a Playwright Chromium executable. When HOME points to an empty folder, set `PLAYWRIGHT_BROWSERS_PATH` to the installed browser cache before running the test. No external Studio checks ran.

## Workbench and privacy follow-up

- Two real worker loops read a nonce from a project file, with replies held by a scripted provider. The lead accepted another chat while both remained active. A new instruction reached only Coder, Ops stopped and Direct chat displayed the corrected answer. This verifies routing and interaction. It cannot measure local model contention. An earlier screen showed zero running tasks while both workers were active. F displayed two while they worked and zero after both ended. A regression covers the menu and Awake counts.
- A private dashboard response now omits raw tool output, inbox, dossiers and internal instructions. Worker commands compare the live run and revision and expose the actual mailbox acknowledgement. Delayed instructions arriving on the final model step invalidate stale actions. A failed callback, event or mailbox delivery leaves a separate warning on the settled result.
- [Desktop switching checks](workbench-switching-report.md) cover specialist tabs, attachments, foreground restoration, long responses and Usage. Local history is immutable. Edit a copy and Retry as draft require the owner to submit the new message.
- Two temporary repositories and two worker branches in one repository exercised real Git operations with scripted model calls. Checks covered byte-for-byte index preservation, unstaged and untracked files, a real conflict, cancellation, cleanup, unrelated worktrees and refusal to discard dirty work. They do not establish performance on an actual production project.
- Personal activity rechecks permission, work and resource limits after discovery. Busy storage, sleep, pause, a new job, grant revocation and resource pressure were simulated. Adaptive timing is opt-in and limited to extending the one-minute local review interval to two minutes. Soul evidence and chat recall are independently controlled. General improvement and a full-day energy budget remain unproven.
- Explicit offline requests in supported English phrasings narrow provider and tool access. A private macOS child could read its project and was denied a sibling file and parent environment secret. A loopback server required a request for local serving. This is a per-turn restriction. It cannot attest to a local model server's own network behavior. Linux containment remains unqualified.

## Installed chat checks

[The browser driver](installed_chat_smoke.py) selects the local model, verifies a first reply, enables **Settings → System → Local chat → Offline only**, reloads, checks the control and status, then wakes the companion. An ordinary project request has no offline wording. The driver requires one explicit offline submission, a successful file read, a matching local model response, a completed verdict, one saved assistant answer before and after reload, an unchanged project and five responsive layouts. It ignores progress text and rejects duplicate requests. The test runs exclusively on synthetic projects.

The preference defaults off and applies to new local workbench turns. It leaves the Gateway permission mode, active tasks, scheduled work and remote connections unchanged. Existing full installations may report **Full access** as the underlying mode. Confirm the global mode before using connected services. Loopback and outbound connections are denied for commands under the strict preference. A local inference server can still proxy calls.

## Commands

Use a clean Git checkout on a disposable account or in an isolated home. Follow [Development](../../README.md#development) to prepare the verification environment, including Playwright and Chromium. Keep the runtime environment separate. Model comparisons execute real code, so isolate the account as well as the projects.

```sh
unset JAEGER_VENV
./install.sh --profile full
./jaeger doctor
checks="$HOME/.jaeger/verify-venv"
app="$HOME/.jaeger/venv"
cache="$HOME/.cache/jaeger/web"
JAEGER_VENV="$checks" ./jaeger verify full
JAEGER_VENV="$checks" JAEGER_UI_CACHE="$HOME/.cache/jaeger/verify-web" ./jaeger verify frontend
"$checks/bin/python" -B dev/scripts/check_macos_workbench.py --preflight
"$checks/bin/python" -B dev/scripts/check_installed_menu.py --root "$PWD" --venv "$app" --cache "$cache"
"$checks/bin/python" -B dev/scripts/check_installed_awake.py --root "$PWD" --venv "$app" --cache "$cache"
"$app/bin/python" -I -B dev/scripts/check_workbench_extensions.py
"$checks/bin/python" -B dev/scripts/check_workbench_chat.py --venv "$app" --cache "$cache"
"$checks/bin/python" -B dev/scripts/check_workbench_chat.py --workers --venv "$app" --cache "$cache"
"$checks/bin/python" -B dev/scripts/check_workbench_chat.py --switching --venv "$app" --cache "$cache"
"$checks/bin/python" -B dev/benchmark/installed_chat_smoke.py --root "$PWD" --venv "$app" --cache "$cache"
"$app/bin/python" -B dev/benchmark/installed_gateway_battery.py --root "$PWD" --venv "$app"
"$app/bin/python" -B dev/benchmark/installed_agent_comparison.py --installed-only --only jaeger --variant base --cases reconcile recover resume bugfix
"$app/bin/python" -B dev/benchmark/installed_agent_comparison.py --installed-only --only jaeger --variant changed --cases reconcile recover resume bugfix
```

The browser smoke needs Playwright for Python and Chromium. The workbench drivers use controlled provider replies. The installed chat, battery and comparison commands use local inference. Keep raw trial directories private. They contain messages and temporary project paths.

For Qwen4 on a local oMLX instance, set `OMLX_API_KEY` in the environment. The following command uses the default loopback port 8000. Pass `--omlx-port` to the battery for a separate test instance. Keep other heavy models unloaded.

```sh
"$HOME/.jaeger/venv/bin/python" -B dev/benchmark/installed_gateway_battery.py \
  --root "$PWD" --venv "$HOME/.jaeger/venv" \
  --omlx-model Qwen4-35B-A3B-oQ3e-mtp --timeout 180
```

The 27 cases each get a new Gateway and project. The managed HTTP case requires loopback and an unused local port 8931. The other 26 run with strict offline controls. Count timeouts and missing replies as failures. The driver applies the turn deadline from run admission through saved-reply verification, including stalled streams. Allow up to three additional seconds to verify cancellation. A timed out command without a matching cancellation receipt remains unconfirmed. Setup, teardown and independent grading are outside that deadline. Per-task time and tool limits are independent.

### Benchmark checks

Local backend verification and the backend CI job include the tests under `dev/benchmark`. The two batch tests exercise the real Gateway and worker with scripted models. Each writes five batches, checks the IDs on disk and delivers a single summary. No cloud account is required. Run just this directory with the development environment active.

```sh
python -B -m pytest -q -p no:cacheprovider dev/benchmark
```

After the December 12 trials, the exact-answer case compares the whole response after trimming surrounding whitespace. A turn with no terminal event leaves hidden tests outside the project. The local server case compares the entire saved file, including trailing newlines. The Codex reference driver keeps its answer in a temporary directory outside the working files and checks the process exit, terminal events and nonempty answer. The reference-driver tests use a simulated CLI. They carry no live Codex score.
