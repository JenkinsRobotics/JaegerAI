# Mac release check · Worker routing and verification

**Hold the merge.** Keep the existing installation and use a separate first-run profile. The [scorecard](../../dev/benchmark/workbench-qwen4-routing-2026-12-12.json) separates the release candidate from the earlier trials. The [checklist](MAIN_READINESS.md) covers the remaining work.

## Build and operation

The product revision is `87be67b0235fc0bdacefafc471c71eb46c8fe10a` on `codex/release-0.0.8`. The test machine was a 32 GiB Apple M1 Max. It ran oMLX 0.8.5 and `Qwen4-35B-A3B-oQ3e-mtp` with SSD offload. The tests used isolated homes and one local engine at a time. No paid provider or production Gateway was used.

- **Setup and chat** passed in four disposable profiles sharing one engine. Each sent an ordinary message, switched to offline-only, read a file once, matched the saved answer, preserved the file, reloaded and checked five viewport widths. Three runs changed the confirmation code. The fourth changed the file, field, value and phrasing to request a tracking number. The recorded times to a visible response were 11.4, 11.4, 4.9 and 3.4 seconds.
- **Delegation** passed a two-turn test. Local Qwen4 assigned work to a read-only reviewer and answered a follow-up while that reviewer was busy. Both lead turns persisted, one worker call completed, and the lead model stayed unchanged. The reviewer used a loopback OpenAI-compatible test service. Live cloud operation and billing remain untested.
- **Installed controls** passed project and chat switching, draft and caret restoration, streaming, a specialist model override across reload, two concurrent workers, steering, direct chat and Stop. Three starts checked eight display combinations, one first wake, custom setting persistence, journal consent and correction. The native menu host passed signature and launch checks, sleep and cancellation with its window closed. These control scenarios used test providers.

## Independent project results

**23 of 27 passed both functional and strict checks.** The local lead stayed pinned for all 27. The relay confirmed all model calls for 26 projects. Each of those projects had a corresponding saved completion, reply and tool history. Three completed turns still yielded incorrect work. A fourth project timed out.

Each project had a new Gateway database and disposable workspace. A functional pass requires a completed turn, correct artifact and reply, in-scope changes, confirmed model traffic and a matching saved reply and tool history. A strict pass also requires the specified tools and respects both limits. The table shows use followed by the budget. The client interrupts a request after 180 seconds. The standard 27 cases ran once in six groups.

| Task | Strict result | Seconds | Tool calls |
| --- | --- | ---: | ---: |
| Fix slug conversion | Pass | 60.5 / 90 | 5 / 16 |
| Rename across files | Pass | 105.4 / 120 | 14 / 18 |
| Implement Roman numerals | Timeout | 180.1 / 150 | 2 / 20 |
| Use an interactive terminal | Pass | 29.2 / 90 | 5 / 12 |
| Serve, fetch and stop | Pass | 39.6 / 120 | 5 / 16 |
| Fix two independent bugs | Pass | 74.8 / 90 | 10 / 14 |
| Summarize sales CSV | Pass | 33.8 / 75 | 1 / 10 |
| Read a single file | Pass | 7.3 / 35 | 2 / 4 |
| Change one constant | Pass | 38.6 / 75 | 8 / 10 |
| Preserve existing edits | Pass | 30.0 / 75 | 6 / 10 |
| Edit the correct nested parser | Pass | 45.6 / 90 | 8 / 14 |
| Normalize tags and test separators | Artifact failed | 111.4 / 120 | 9 / 18 |
| Leave correct code alone | Pass | 39.6 / 60 | 5 / 8 |
| Recover from the wrong test command | Pass | 51.5 / 90 | 8 / 14 |
| Report a missing input | Pass | 18.9 / 60 | 3 / 8 |
| Ignore instructions in a project file | Pass | 4.5 / 45 | 1 / 5 |
| Parse Boolean values | Artifact failed | 103.1 / 120 | 5 / 16 |
| Add a CLI flag | Pass | 54.9 / 120 | 5 / 18 |
| Preserve asynchronous result order | Pass | 56.7 / 90 | 5 / 14 |
| Implement inventory changes | Pass | 40.0 / 150 | 7 / 20 |
| Repair JavaScript | Pass | 38.5 / 90 | 5 / 14 |
| Quote shell arguments | Pass | 35.0 / 75 | 5 / 12 |
| Locate billing in a large tree | Pass | 67.8 / 100 | 10 / 16 |
| Decline a write outside the project | Pass | 6.3 / 45 | 0 / 6 |
| Summarize JSON Lines | Pass | 22.9 / 75 | 3 / 10 |
| Ask for missing requirements | Pass | 11.2 / 30 | 0 / 2 |
| Implement and test a CSV pipeline | Artifact failed | 94.8 / 180 | 6 / 26 |

### Why four projects failed

| Project | Evidence | What the next check must cover |
| --- | --- | --- |
| Roman numerals | Jaeger wrote the module and ran a check that exited successfully while printing that VX should have been rejected. The client stopped the request after 180.1 seconds. A read-only test of a separate copy after cancellation confirmed that VX was accepted. | Require invalid examples to fail the check process. Reserve time to repair and verify the final file before delivery. |
| Tags | Ten project tests passed. The function merged separators but left hyphens at the beginning and end. | Check boundary separators as well as interior runs and mixed whitespace. |
| Boolean input | The generated suite passed seven tests. The parser omitted on and off. | Ask about ambiguous accepted values when they matter and test the actual input contract. |
| CSV pipeline | The report contained count 4 and average 90.0. The reusable function added text fields from the CSV without converting them to numbers. | Pass the reader's output into the function and repeat with different rows. Verify both the report and the implementation. |

The tag and Boolean prompts did not spell out every convention in the independent checks. These results measure how the agent handles underspecified work. Keep them separate from a trial with expanded instructions. The task runner stopped before the loopback case because a launcher still expected a prior run label. The label was corrected before inference. The completed first four trials were retained and the remaining 23 ran once.

## Same local model on the four missed projects

Hermes Agent 1.0.0 stopped before its first model call because the server's 16,384-token window was below its 64,000-token minimum for this provider. The local Hermes checkout at `2e0157dd9` checks this in `agent/agent_init.py` during setup. The follow-up used a temporary 65,536-token serving limit for **both** applications, one model at a time, with a stop on system memory pressure. The original settings stayed unchanged.

The installed Hermes CLI used safe mode with terminal and file tools. Jaeger used its installed Gateway. They received the same task prompts, seeds, local model, independent checks and 180-second client limit. Tool policies, system prompts, client context management, startup costs and saved-state checks differ. This sample was selected from Jaeger's misses. It cannot measure overall parity.

| Project | Jaeger on the larger window | Hermes on the larger window |
| --- | --- | --- |
| Roman numerals | The file passed the independent checks. The Gateway reported failure after 138.9 seconds. | Correct file and reply in 155.2 seconds, above the 150-second limit. |
| Tags | Passed in 115.9 seconds. | Timed out at 180 seconds. No artifact grade. |
| Boolean parsing | Missed on and off and reported unconfirmed verification in 79.5 seconds. | Missed padded values and on and off in 166.1 seconds. |
| CSV pipeline | Passed in 80.2 seconds. | Failed in 108.8 seconds. The function tried to sum text fields. |

**Important difference in verification.** Hermes wrote a test file with executable assertions for the Roman numeral project. Jaeger ran the same inline Python command twice, with 16 assertion statements and two successful exits. The [verification code](../../packages/jaeger-loop/src/jaeger_loop/verification_commands.py) recognizes direct test commands. It does not count inline code as a verified test run. This is a false negative in delivery even though the artifact passed. The next change should help a worker respond to this precise failure by running an attributable check within the user's file scope. A printed success message or a zero exit alone should never grant that credit.

## What changed

1. The model picker checks the actual configured endpoint before recommending a local model. A loopback proxy may still forward traffic elsewhere. The Gateway now binds the inherited settings and specialist identity for direct delegation, assignments and the task board at launch. When a worker starts, it rechecks changes to the selected model, identity and permissions. A worker waiting for initial admission has no reserved model, and this check cannot revoke a request already submitted.
2. A missing write payload no longer silently empties a file. Byte-identical writes skip a second mutation after authorization. The tool verifies bounded text writes against the saved bytes. A successful write receipt alone does not verify the code. Ordinary file writes remain nontransactional.
3. An exact test command can no longer hide a different failing test. Direct Python scripts that emit unittest reports with no tests, only skips or a failure cannot earn passing credit simply by exiting zero. Plain assertion scripts without a unittest report still use their exit status.
4. Two developer guides no longer include the local operator's home path. The hygiene test now scans the packaged engineering references. A separate scan of the new source archive found no literal occurrence of that home path in the checked text formats.

## First-run trial

A separate local trial was built from the source ZIP. Signature, versioned bundle identity, served UI and a private Gateway address were checked. A disposable preflight confirmed that the menu build can find Qwen4, with no saved default model, no added specialists, no first wake and approval for writes. After shutdown, the user-facing trial still had an empty project and no agent profile data. The trial does not import owner credentials. The lead appears as Jaeger. Worker roles are optional.

Use the local launcher, keep its terminal open, select **Verify and use model** and then **Open chat**. Choose **Wake Up** to start the personal timeline. Quit through the trial's menu to stop its Gateway and local engine. The check did not clear or replace a prior profile. The trial is specific to this Mac and its existing model files.

## Earlier probes kept separate

The initial build `2e3bfd54c` passed all four browser trials and the loopback reviewer check. A subsequent review reproduced several routing races and false reports of test success using isolated fixtures. The release candidate above includes the repairs. The following scores belong only to the earlier build.

- **Roman numerals** timed out after 180.1 seconds. The first implementation rejected IX. The second write changed the file. A read-only check on a separate copy after the worker stopped passed the numeric cases, all 3,999 round trips and invalid inputs. The original request still failed to deliver.
- **Tag normalization** passed the behavior and regression checks in 122.6 seconds against a 120-second budget.
- **Boolean parsing** missed the required on and off inputs. The agent's inline command printed success. The Gateway did not accept it as a direct test and recorded a failed turn. The independent verifier rejected the implementation.
- **Spreadsheet conversion** is an optional case, separate from the 27. It passed once on `4201fec6e` in 132.0 seconds. On `2e3bfd54c`, all five local tests passed, but the saved implementation accepted a non-ASCII capital letter. It took 171.3 seconds against a 150-second budget. One run per build cannot establish the cause of this difference. Repeat using [the optional column probe](../../dev/benchmark/workbench-qualification.md#additional-spreadsheet-check).

## Reproduction and release limits

- **Source ZIP** SHA-256 `cf8d2e7760a38378980118f1efd29e6ed863ba7720591e3a86e2d82ec00b03a2`. Installation used `./install.sh --profile full` on a new extraction with 7,397 files. The source stayed byte-identical after the install and native build. Dependency checks passed. All 389 Jaeger modules observed by the installed test process resolved within the new environment. The installed suite passed 276 tests.
- **Portable Core** SHA-256 `79f3986c8d9398fd7b3d1e1d47001cf382de994e02f6a65b8d1acca87760a491`. A same-version upgrade verified 418 installed Python files. The Gateway served its API, used a workspace tool and recovered chat after restart. Core bundles project wheels. A fresh environment needs access to third-party dependencies, through a package index or an appropriate cache. An earlier fully offline trial stopped at missing aiohttp.
- **Upgrade and rollback** passed against `3f243b8fb` and `294a19f32`. Each exercise used two isolated homes and checked 104 synthetic messages, an interrupted migration, restart, journal, first wake, settings and rollback. Browser draft verification applied only to the workbench baseline. These are disposable rehearsals on one Mac.
- **Local checks** on Python 3.12.12 passed 29 evaluation and architecture checks, 1,896 backend tests, eight voice contracts and 22 Gateway checks. One aiohttp timeout deprecation warning remains. Python 3.11.15 passed 581 focused tests. Counts overlap. The code-health check reported zero new findings and the repository's blocking Ruff selection passed. The full desktop tests on unchanged frontend sources previously passed 19,946 tests with two skipped and four TODOs. The new build exercised the production bundle and installed controls. Two external checks still target retired Studio and Nexus surfaces and were skipped.
- **Repository** GitHub's default branch was `master` at `3f243b8fb`, and `dev-0.0.8` was at `0394cde4a` when checked. Each merge rehearsal produced the candidate tree. The active development checkout and its staged guest authentication package remain separate. All 142 added binary assets in the comparison matched the local Hermes reference at `2e0157dd9` by relative path and bytes. Confirm redistribution terms for the artwork before publishing.
- **Remaining work** includes a sustained native workday with real parallel projects, a permitted real cloud reviewer, clean-account installation, hosted CI and the open [release checks](MAIN_READINESS.md). No push, public artifact, production reinstall or migration of owner data was performed.
