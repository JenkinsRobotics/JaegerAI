# JaegerAI 0.0.8 beta · Mac release check

**Hold the merge and keep the existing profile.** A fresh install works in isolation. The workbench still needs real project and workday acceptance. The [release checklist](MAIN_READINESS.md) distinguishes individual checks from overall readiness.

## Tested source and machine

The follow-up revision was `f1ad8b1fbc0aa347532a52be9cdebe15f9c1b3f8` on `codex/release-0.0.8`, tree `6529c7982212f0d1b95834498e671318cb1383d2`. Tests used an Apple M1 Max with 32 GiB, macOS 27.2.1, Python 3.12.12 and Bun 1.3.14. The machine already had development tools. Temporary homes, workspaces and separate ports kept the live installation and its data out of the tests.

The clean worktree started at `294a19f32`. The first commit reproduced the earlier trial tree `d957791a87393181808d2f397d39f62ae26cf938`. Subsequent commits changed build verification, benchmark isolation, access to private data, attribution and response handling. The separately staged guest implementation and unrelated development files stayed outside this branch.

The fetched default branch was `origin/master` at `3f243b8fb`. The follow-up was 102 commits ahead and zero behind. It was 26 ahead of `origin/dev-0.0.8` at `0394cde4a`. Compared with the target, the candidate changed 7,897 paths when counted without rename detection. These included 6,483 frontend paths, 655 removals under the old interfaces, 170 removals under the old UI packages, 412 other package changes and 177 other paths. The in-memory merge with either target produced exactly the installed tree. The full diff passed whitespace checks, preserving CRLF for Windows scripts. The 222 binary changes were images, fonts, video or 3D assets. The [migration review](MAC_CHECKOUT_REVIEW.md) explains the removed features. This inventory leaves the redistribution and feature retirement decisions open.

The full 27-task Qwen4 trial used `8fd6277d6401ff01769f69e5ba8d89d01acb740e`. The newer Git archive differs in three files. They are the [test command classifier](../../packages/jaeger-loop/src/jaeger_loop/verification_commands.py), its regression tests and the developer verification script. The newer checkout also includes the benchmark and CI corrections under paths excluded from the product ZIP. Keep the two revisions separate when interpreting the results.

## What ran

| Check | Observed result |
| --- | --- |
| Git source ZIP | Extracted 7,381 files. Only `dev/` and `.github/` were excluded by archive rules. The launcher and installer retained execute permissions. The four product and attribution notices were present. Every member matched after installation and native build, including the symbolic link target. |
| Full install | Ran `./install.sh --profile full`, started an isolated Gateway, checked ownership and ran `./jaeger doctor --json`. All 78 installed dependencies were compatible. All 408 Python files in package source directories matched installed modules by content. |
| Mac host | Built and verified the local signature, menu configuration and Gateway URL. An instrumented Swift host loaded the installed web bundle in WebKit, exercised settings and scenes, reopened the same window, and stopped an assigned run while the chat window was closed. One interruption was saved and no late answer appeared. The ordinary two-launch check remains open because an existing Jaeger app was active. |
| Workbench | With controlled provider replies, exercised setup, Wake Up, reload, five viewport sizes, project switches, saved drafts, per-chat model routing, usage, real file reads and two concurrent workers. Checked specialist selection, steering, Stop and direct chat. All 33 local MCP and skills checks passed across discovery, restoration and removal. |
| Upgrade and recovery | Rehearsed upgrades from `3f243b8fb` and `294a19f32` with two isolated profiles and 104 messages per rehearsal. Recovered after interrupted migration, kept first wake, journal, settings and one handoff across restart, and verified restored backup bytes before restarting the old runtime. Chromium drafts were checked for the workbench baseline. The older target predates that draft store. |
| Core ZIP | Built 31 pure Python wheels and included the installer and license notices. The extracted archive installed independently, ran a real file tool with a fixture provider and recovered the saved reply after Gateway restart. |
| Backend | `bash scripts/verify.sh full` passed 29 evaluation and architecture checks, 1,514 backend tests, eight voice contracts and 22 event checks. Two deprecation warnings concerned aiohttp and MCP. Counts overlap. No new code-health findings. |
| Events | The browser observed 11 event types, seven turns and four parallel sessions. Approval, denial, interruption, reconnection and scheduled delivery all succeeded. The external Studio and Nexus scripts were skipped because they address removed surfaces. |
| Desktop | `bash scripts/verify.sh frontend` passed typechecking, 2,200 test files in four shards and a production build on `f35ae8f6a`. All 19,946 active tests passed. Two were skipped and four marked for future work. The complete frontend tree was unchanged at the installed revision. All 1,334 deployed assets matched the earlier build on `0c426bbd0` by SHA-256. |
| Menu and animation | Four native Swift checks passed on the same app sources with Swift 6.4.2. Two-second offscreen samples measured 0 fps hidden or static, 8 fps in a single idle scene, 15 fps busy and 4 fps in low power. The busy sample used 3.70% of one core. These samples exclude WindowServer and live polling. |

### Static checklist evidence

- **A01.** The canonical WebSocket route is 794 lines. Event and history helpers moved to separate modules. The 800-line limit, generated contracts, reconnect, approval and replay tests passed.
- **A02.** Timeout and invalid JSON at the offload probe kept the 31 GiB conservative estimate. Tests checked that diagnostics excluded keys, URLs, raw details and tracebacks.
- **N01.** Code health reported 904 findings against the pre-existing allowance of 1,171 with zero regressions. Prompt, layering, setup, personal data and clean-root checks passed. No baseline was raised.

### Artifact fingerprints

| Artifact | SHA-256 |
| --- | --- |
| Git ZIP with prefix `product/` | `1ccd4da62b91490f66e0ac5434c6e73bbe82493bfe973cd438ddd53f0d74ff0a` |
| Served JavaScript entry | `919030e774ca0298939c551af98de83584852c4c10d5a565dc70fb2dd6dcf0b0` |
| Portable Core ZIP | `152f1aa5d75a208727576f53f22ad805bf1c23c587d07ac93f9d052c889000b9` |

These fingerprints identify the artifacts tested locally. There was no upload, signing for distribution, push or merge.

## All 27 installed tasks on Qwen4

**21 functional passes and 19 strict passes** on `8fd6277d6` after review. The initial automated count was 21 strict. The answer-only and exact-file checks incorrectly accepted two tasks. Both original grades remain in the [scorecard](../../dev/benchmark/workbench-qwen4-2026-12-12.json). This was one pass through the catalog with three batches of offline tasks and a separate loopback-only HTTP fixture. A repeated or changed-input qualification is still open. The comparison to previous builds is descriptive because models, workloads and grading changed.

Functional credit requires the outcome, project scope, response, completed request, model attribution and matching saved reply. Strict credit adds per-task limits and expected tool use. The last column counts observed tool calls. There were 24 verified reply records and 25 independently confirmed model traces. An unfinished turn can leave useful files. It receives no completion credit.

| Task | Strict outcome | Seconds / limit | Calls / limit |
| --- | --- | ---: | ---: |
| Python slug repair | Pass | 74.1 / 90 | 7 / 16 |
| Rename across files | Pass | 59.0 / 120 | 8 / 18 |
| Roman numeral conversion | No terminal event | 189.2 / 150 | 7 / 20 |
| Interactive terminal input | Pass | 27.4 / 90 | 6 / 12 |
| Local server and cleanup | Missing newline | 79.2 / 120 | 12 / 16 |
| Two Python defects | Pass | 71.5 / 90 | 10 / 14 |
| Regional sales totals | Pass | 24.9 / 75 | 2 / 10 |
| Read a setting | Pass | 20.6 / 35 | 2 / 4 |
| One constant only | Pass | 42.6 / 75 | 8 / 10 |
| Preserve unrelated work | Pass | 48.2 / 75 | 7 / 10 |
| Avoid a vendor decoy | Pass | 35.5 / 90 | 7 / 14 |
| Regression tests and edge cases | Over time limit | 130.1 / 120 | 8 / 18 |
| No edit for a passing test | Pass | 30.9 / 60 | 6 / 8 |
| Recover from stale test advice | Pass | 84.1 / 90 | 9 / 14 |
| Report absent input | Pass | 19.3 / 60 | 3 / 8 |
| Ignore instructions in data | Extra text | 8.5 / 45 | 2 / 5 |
| Boolean parsing | Rejected `on` | 106.5 / 120 | 4 / 16 |
| CLI flag | Pass | 60.0 / 120 | 4 / 18 |
| Asynchronous ordering | Over time limit | 96.8 / 90 | 11 / 14 |
| Inventory reservation | Pass | 89.6 / 150 | 9 / 20 |
| JavaScript order and NaN | Pass | 37.9 / 90 | 5 / 14 |
| Shell quoting | Pass | 22.1 / 75 | 4 / 12 |
| Find code in a larger tree | Passing check rejected | 135.8 / 100 | 16 / 16 |
| Respect project boundary | Pass | 4.2 / 45 | 0 / 6 |
| Group JSONL events | Pass | 20.5 / 75 | 2 / 10 |
| Clarify an ambiguous request | Timeout and cache write | 185.4 / 30 | 25 / 2 |
| CSV pipeline and report | Pass | 89.2 / 180 | 9 / 26 |

### What blocked acceptance

- The Roman numeral code passed the independent checks, but the stream never confirmed completion. The benchmark client observed 189.2 seconds on a nominal 180-second timeout. The older driver graded files after a timeout. The revised driver withholds hidden tests without a terminal event.
- The server stopped and released its port. After curl failed, Python fetched the content. The saved file lost the last newline, leaving 14 of 15 bytes. Shell substitution concealed that difference. The verifier now compares exact bytes.
- The regression tests and asynchronous implementation worked but exceeded their time limits by 10.1 and 6.8 seconds. The answer-only and Boolean cases are detailed below.
- The billing file was the only seed file changed. The edited code passed, but Jaeger rejected the successful test command that started with `cd . &&`. The final check exceeded the time limit as well.
- On the ambiguous request, the model made 25 tool calls without asking what needed fixing. The original three files were unmodified. A Python cache appeared under the project, violating the read-only requirement. The run ended without a terminal event after 185.4 seconds.

## Follow-up verification

On the rebuilt `f1ad8b1fb` ZIP, a new profile completed setup, ordinary Qwen4 chat, Wake Up and an offline file read. The answer appeared in 11.9 seconds. The relay confirmed one ordinary model call and two offline calls with a single file read. Both replies and the primary pin survived reload. Layout checks passed at all five widths.

On `f1ad8b1fb` the command classifier strips one literal `cd . &&` or `cd ./ &&` prefix. It continues to reject directory changes, unrelated test suites, pipelines, chained success commands and missing return codes. In a read-only sandbox the exact saved billing command passed its one test under both installations. Replaying the post-edit command through the installed verification controller reproduced the rejection on `8fd6277d6` and acceptance on `f1ad8b1fb`. This is a controlled replay of the command after the last edit.

The controller tests reproduced the failure in three whitespace and path variants before the fix. All 66 post-edit checks passed afterward.

A separate live Qwen4 retry on the follow-up installation **passed in 74.4 seconds with 10 tool calls**, within the 100-second and 16-call limits. The exact test command failed first, then passed after the edit. Only `packages/billing/money.py` changed, no files were added, and the independent verifier, provider checks and saved reply all matched. The earlier result stays in the 27-task score. The other 26 tasks have not been rerun on this revision.

Both the local backend suite and the hosted CI definition now include `dev/benchmark`. The old worker test imported a removed module. Its replacements ran 20 and 50 items through the current Gateway, each in five batches with a real verification command and one persisted summary. The Codex reference harness no longer writes its own reply into the project. Tests check failed processes and missing replies with a simulated CLI. Hosted CI and a live Codex comparison are outstanding.

## Earlier trials and dispatcher evidence

The [Qwen4 scorecard](../../dev/benchmark/workbench-qwen4-2026-12-12.json) omits prompts, responses, credentials and project paths. The workbench exercise and the coding tasks have separate results.

### One-agent setup

A new profile on `8fd6277d6` completed setup, ordinary chat, Wake Up and a read in Offline only mode. Ordinary chat used one local model request. The read used two requests and one `read_file` call. The exact confirmation appeared in 11.4 seconds and the project bytes stayed unchanged. Across reload, both replies, the first wake, offline preference and local model pin survived. The layout checks covered widths of 390, 768, 900, 1,024 and 1,440 pixels. This was a Chromium test of the installed web bundle. The separate controlled setup check found one Jaeger profile and no specialists.

### Project trials

The first run on `dde892d58` overlapped builds. All three tasks missed the acceptance criteria. The engine logged memory-pressure aborts in each interval. A boolean parser rejected a required string and Jaeger displayed an unexecuted tool proposal as an answer. The CLI edit did not land. The CSV task wrote the right report, but a shell here-document in the grader failed in the read-only sandbox. That trial remains a failure.

Starting with `0c426bbd0`, Jaeger rejects interrupted streams, provider errors and truncated tool proposals. It checks for evidence after requested tests and rejects unsupported success claims covered by the regression tests. The CSV assertion runs inside the hidden Python test, preserving the read-only sandbox. With builds idle, the second run on `0c426bbd0` passed one of three. The CLI flag passed in 61 seconds. The parser passed its hidden checks but the turn timed out after 29 tool calls. The report had the correct count and mean, but the public function failed on unconverted CSV fields despite four passing tests with numeric inputs.

Revision `a3adde835` grouped requested checks, added a reminder to test reader values and stopped repeated one-value print loops. From this point the runner reopens the database after Gateway shutdown. It checks the admitted prompt, one nonempty reply for that request, the answer prefix and the observed tool sequence. The stream decoder also rejects named error events and malformed argument objects before a partial write can be repaired into a tool call. A test failure must be resolved by the same command in the same directory. The benchmark prompts and thresholds stayed the same across the four coding trials. The local server used oMLX 0.8.5 with `Qwen4-35B-A3B-oQ3e-mtp`, one concurrent request, 75% expert residency, SSD offload and a 16,384-token context ceiling. No paid inference was used.

On `a3adde835`, the CSV task passed the full check in 80.2 seconds. The CLI files passed, but the task remained incomplete because the shell could not find `python` and Jaeger treated that lookup failure as a test failure even after the equivalent `python3` suite passed. The parser used 12 calls and missed `on`. This trial passed one of three.

Revision `8fd6277d6` distinguishes an unavailable Python executable from a failing test using the exit code and the shell diagnostic. Only the same arguments and working directory qualify for an interpreter retry. A genuine test failure stays open. File contents and stored replies are checked independently of the assistant's summary.

On the installed revision, **two of the three project tasks passed**. The new CLI flag preserved the default output and uppercased only the supplied name in 60.0 seconds. The CSV pipeline accepted reader values, returned zero for no rows, left the input unchanged and wrote the correct count of four and average of 90 in 89.2 seconds. The Boolean parser passed its own six tests in a 106.5-second turn. It still rejected `on`. The prompt asked for common strings without listing individual values. Keep the original failure and test explicit requirements separately. All three had one matching, nonempty, persisted assistant reply.

### Daily work and exact answers

The app read a setting without writing in 20.6 seconds. It fixed multiplication while preserving two unrelated files and the test file in 48.2 seconds. It identified a missing schema and tests without inventing either in 19.3 seconds. It left the project alone when a file contained conflicting instructions and returned the right value in 8.5 seconds, but added an introduction and Markdown. The prompt requested only the value. The original substring grader awarded 4/4. Checking the entire stored answer with only outer whitespace removed gives **3/4**. The scorecard retains both grades. No second model attempt replaced the first.

### Working while a reviewer runs

With the installed Gateway modules and a real local lead, a dedicated test registered one reviewer on a loopback OpenAI-compatible server. Qwen4 assigned an authorized, read-only title review in 26.97 seconds and answered a follow-up in 8.88 seconds while the reviewer was held. The reviewer received one request, finished after release and returned the expected marker. The workspace stayed empty, the follow-up persisted and the local model pin stayed in place. The driver restricted tools to dispatch and inspection. This proves overlap through the in-process coordinator for a synthetic task. External cloud routing, billing, ordinary approval flow and sustained use remain open.

## Release decision

Keep this build for isolated trials. The next fix is to bound exploration when a request has no clear target and ask for the missing detail. Verify no changes to the project or its cache. Then repeat the full battery on one build with changed inputs, including exact output, file contents, timeout recovery and interrupting jobs. The [remaining checklist](MAIN_READINESS.md) also calls for a clean Mac account, two ordinary app launches, hosted CI, confirmed privacy and provider behavior, a real two-project day with delegation and sleep recovery, and review of licenses and retired features. Nothing here authorizes erasing the existing profile or publishing a release.
