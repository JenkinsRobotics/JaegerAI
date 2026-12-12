# Sands of Time resource check

On 2026-12-11, an arm64 Mac running macOS 27.2.1 rendered the workspace
at 8 fps when idle, 14.66 fps while busy and 4 fps with the power limit.
Moving the scene outside the viewport or sending the Mac occlusion signal
stopped recurring draws. Across 46 deliberate chat submissions the Gateway
received exactly 46 matching executions. The fixture used no model.

**Recommended starting settings.** Keep the floating desktop scene off.
After first wake, show the workspace at 20% opacity and the menu scene only
when the menu opens. Use 8 fps at idle, allow 15 fps while working and limit
both to 4 fps in Low Power Mode. Respect Reduce Motion and offer a static
scene. This keeps the visible idle scene below 1% renderer CPU in this sample
and avoids continuous desktop rendering. The menu still shows task status
with all artwork disabled. Settings remain individually adjustable.

## Workspace

The test used a single fresh headless Chromium process with the production
React canvas, chat adapter and loopback Gateway. Each row covers three seconds
after a 350 ms settling interval. CPU percentages use one logical core as
100%. The GPU process column measures CPU time consumed by that process.
The heap column is an end-of-sample JavaScript heap reading. Chat time is the
median of five additional sequential submissions per mode, from submit to
verified completion using a deterministic echo executor. One earlier warmup
submission was excluded.

| Mode | Frames | fps | Renderer CPU | GPU process CPU | Heap MiB | Chat ms |
|---|---:|---:|---:|---:|---:|---:|
| Off | 0 | 0 | 0.02% | 0.00% | 5.39 | 13.1 |
| Idle | 24 | 8.00 | 0.68% | 0.56% | 5.87 | 13.4 |
| Busy | 44 | 14.66 | 1.18% | 1.09% | 6.10 | 13.2 |
| User power limit | 12 | 4.00 | 0.34% | 0.31% | 6.36 | 13.6 |
| Mac low-power signal | 12 | 4.00 | 0.33% | 0.29% | 6.50 | 12.7 |
| Mac occlusion signal | 0 | 0 | 0.01% | 0.00% | 6.58 | 13.4 |
| Outside viewport | 0 | 0 | 0.01% | 0.00% | 6.65 | 12.0 |
| Reduce Motion | 0 | 0 | 0.01% | 0.00% | 6.71 | 13.9 |
| Motion disabled | 0 | 0 | 0.32% | 0.00% | 2.93 | 14.4 |

The browser harness injected the two Mac signals at the WebKit event boundary.
The offscreen case used a real intersection change. The harness counts clears
of the mounted canvas, excluding its backing strip. A static scene still
paints once when first shown and can repaint on a new snapshot. Garbage
collection, caches and the repeated chat submissions affect the heap readings.

## Menu and desktop

The optimized Swift test called the production drawing code with 2× AppKit
bitmap contexts. Each row covers two seconds after an initial draw. The test
schedules frames from the production cadence rule. CPU time, physical memory
footprint at sample end and energy delta are process readings. Energy uses
macOS `ri_energy_nj` converted to millijoules.

| Surfaces and state | Frames per surface | CPU | Footprint MiB | mJ |
|---|---:|---:|---:|---:|
| Off | 0 | 0.00% | 5.20 | 2.49 |
| Menu idle | 16 | 1.08% | 6.44 | 74.19 |
| Desktop idle | 16 | 0.91% | 6.84 | 62.81 |
| Menu and desktop busy | 30 | 3.61% | 6.84 | 249.98 |
| Both busy under power limit | 8 | 0.94% | 6.84 | 71.81 |
| Both static | 0 | 0.00% | 6.84 | 8.07 |

## Remaining release evidence

These short runs establish frame limits and a starting cost estimate.
They cannot establish hardware GPU usage, WindowServer cost, whole-device
energy, sustained memory growth or latency with real model inference.
The native test checks the hidden and Reduce Motion rules directly.
The Mac event source and the cost of all three surfaces together still
need an on-screen recording with the installed app. Compare the same
workload with each surface, all three, all off and fully covered, including
battery operation and a real system power transition. Capture GPU,
energy and frame delivery in Instruments alongside repeated chat timings.
Keep K08 open until that evidence is available.

## Reproduce

Use a development checkout with desktop dependencies installed, Python
Gateway dependencies, Playwright Chromium and Bun. This run used Bun 1.3.14,
Playwright 1.64.1 and Apple Swift 6.4.2. Run from the repository root on Mac.
Both probes keep generated files outside the checkout.

```bash
python -B dev/scripts/check_sands_budget.py --seconds 3
scratch="$(mktemp -d)"
xcrun swiftc -O -module-cache-path "$scratch/cache" \
  apps/macos/{Awake,WorkMenu,SceneViews}.swift dev/tests/macos/SandsBudgetTest.swift \
  -o "$scratch/SandsBudgetTest"
"$scratch/SandsBudgetTest"
```
