# Jaeger AI 1.0.6

Jaeger AI now uses the complete Jaeger Agent 1.6.0 interface as its application
foundation, with Jaeger AI's existing Gateway remaining the only inference,
policy, memory and worker authority. Existing personal state and credentials are
not replaced. New Studio profiles use Pill-Bot / Obsidian; the application and
menu bar remain named Jaeger AI.

## Integrated work

- The complete foundation source inventory and hashes are in
  `jaeger_ai/interfaces/studio/web/upstream.json`, pinned to Agent
  `62b6c058d10af8240e67d0e972155bfec89b244c`. This includes inline tool activity,
  queue/steering, OEE, shared work views, recovery receipts, messaging setup,
  avatars, character editing, outputs, scenes and settings.
- All commits from the other developer's `release/1.0.6` through `1272015ec`
  are merged. Live Office, 3D specialist labs, the default roster, continuous
  worker fleet, goal dossiers, grants, assignments/DAG board, check-backs,
  internal agent logs and the updated approval system are retained.
- Live Office, assignments and logs have direct destinations in the new shell.
  Opening them does not start an extra chat, agent engine or microphone.
  Existing media, research, feed, models/JEV, hardware, voice and settings views
  remain available through product composition.
- Native client and Gateway approval requests both remain actionable. Saved
  Gateway permission rules are inspectable and revocable. Gateway-only controls
  still enforce their authority; a client setting cannot grant tool access.
- Interrupted work retains tool evidence. Recovery checks the Gateway before
  allowing continuation, avoiding duplicate work after a lost client connection.
- Core archives now include the foundation, Gateway feature pages and live
  client. Installed UI bundles do not require a Node.js source build.

## Quality fixes

The integration review corrected missing durable activity IDs, Windows
PowerShell destructive-command detection, implicit destructive approval in Full
Access, macOS sandbox outbound-network rules, autonomous model-routing cache
identity and successful code output being polluted by interpreter diagnostics.

## Verification and limits

The automated product suite drives a real Gateway/Operator connection with
isolated temporary state and deterministic inference. It verifies file creation,
inline activity after reload, Office imagery and navigation at desktop, tablet
and phone widths. Backend suites cover Gateway, autonomy, orchestration,
permissions, tools, routing, contracts and packaging. CI also builds and installs
the portable release on Linux, Windows, Intel macOS and Apple Silicon macOS.

Telegram/Discord live-account checks remain explicitly deferred by the owner.
Physical hardware, cloud accounts and OS-level voice/camera permissions require
validation with the intended devices and credentials. Responsive browser tests
are not a claim of native mobile or physical-device certification.

## Updating

Back up your existing Jaeger state and install the new Core bundle or update the
source checkout. Restart the Gateway from this version before opening Studio;
Studio requires the `studio_contract: 1` protocol. Run `jaeger open` for the new
shell, or launch `python -m jaeger_ai.interfaces.nexus --browser` from a source
checkout. The previous live shell remains available using `--legacy`.
