# Mac workbench comparison · 2026-12-11

Keep the development branch open. Jaeger’s main workspace uses the Hermes-derived renderer with a Jaeger Gateway adapter. The shared layout makes navigation familiar. Several inherited controls still lack a matching Gateway operation.

This is the original exploratory comparison. See the [installed-build evidence](workbench-qualification.md) and [subsequent desktop tests](workbench-switching-report.md) for later fixes, regressions and current limits.

## What was exercised

The comparison ran the installed Hermes Agent 1.0.0 Desktop Webapp and an isolated production build of Jaeger in separate headless Chromium contexts. Each used a temporary home, a private loopback port and a disposable project. The browser blocked off-machine requests. A local relay checked the requested and served model, Qwen3.5 9B. The full native Hermes Electron shell was outside this test. A separate Swift harness loaded the Jaeger workspace in WKWebView and exercised the menu, Wake Up, settings and Sleep.

- Both apps retained an unsent draft across navigation, read a random code from a project file, saved the assistant response and reopened it after reload.
- The first sweep included chats, search, filters, agent menus, connections, market, library, routines, notifications, settings, model, effort, voice options, attachments, project and approval menus, and the right panel. Opening a form does not establish that submitting it works.
- The next sweep confirmed selection of all four Library tabs, exercised System and About, and narrowed both windows to 900 × 760. The chat list needed reopening after resize.
- Hermes offered a guided first assignment. Jaeger opened directly into five agents. A future first-run flow should show where the project, agent and approval mode come from before offering an assignment.
- Jaeger’s menu, floating scene and workspace scene have independent visibility settings. Lifetime begins on first wake. Linking finished requests to the journal is opt-in. There is no background inference, personal growth algorithm or learned identity in this milestone.

## Repeatable acceptance checks

1. Use disposable homes, project directories and local ports. Keep the desktop account, service configuration and production Gateway isolated. Use a clean production build and a freshly installed set of wheels.
2. Put an unpredictable code in `dispatch.txt` inside the project. Ask both apps to read the file and return just the code. Never include the answer in the prompt.
3. Wait for terminal execution, a saved assistant message, and a matching answer after reload. A matching string in a streaming preview or tool output is insufficient.
4. Start a Coder chat. Inspect the canonical creation request for the agent and workspace. Check for the specialist instruction marker at the model boundary without saving the prompt. Reload and send a second turn. Require one session ID, two completed requests and the same project, sidebar owner, composer name and model-side specialist on both turns. This passed after the routing fixes.
5. Open Usage, choose 7, 30 and 90 days, then refresh. This test recorded two model calls on the Gateway. Count the shared ledger once across all profiles. Open Providers & Keys, return to Chats and check for stale errors.
6. Run the independent four-case battery from the repository root with Hermes on PATH, Ollama running locally and the Jaeger virtual environment selected. Both agents may execute code. Disposable directories provide no OS-level sandbox.

```sh
"${JAEGER_VENV:-$HOME/.jaeger/venv}/bin/python" -B dev/benchmark/installed_agent_comparison.py --installed-only
```

| Case | Hermes | Jaeger |
| --- | --- | --- |
| Repair slugify and pass four tests | Pass | Pass |
| Reconcile orders and write the JSON artifact | Pass | Missing summary.json |
| Observe failure before fixing the input | Missed first failure | Missed first failure |
| Resume and recall two facts | Pass | Pass |

The CLI and Gateway trials used separate invocations. The Jaeger trial preceded the final specialist routing changes. Both repairs yielded 19, but each attempt log contained only a successful run. The earlier handoff scored 4/4 and 3/4. A single sample cannot establish a regression or speed advantage.

## Findings at the original comparison

- Before reporting work complete, verify the requested output exists and satisfies the task. Preserve a required failing run in the evidence. Recheck with new fixtures and repeated trials.
- Layout editor file browsing, System logs, memory and curator views, cloud machines, the ElevenLabs voice catalog and per-tool analytics requested unsupported operations. Local custom endpoint editing remains unavailable. The local Usage view shows the whole Gateway ledger.
- The blocked Hermes market fetch is inconclusive for an online installation. Sign-in, remote integrations, credential writes, real microphone input, destructive actions, long-running background handoffs and energy use need independent verification.
- Existing external Studio and Nexus harnesses target retired surfaces. Update them for the workbench before release qualification.
