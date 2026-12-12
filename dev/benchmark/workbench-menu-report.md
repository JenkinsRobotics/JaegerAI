# Mac menu and Stop verification

The instrumented Swift host passed all four groups on the fresh K installation. It loaded the installed web bundle into WKWebView and used native NSMenu actions with a real local Gateway. The model fixture held a synthetic reply so the test could stop the correct request while the main window was closed.

| Action | Required observation |
| --- | --- |
| Wake Up, settings and Activity | The right dialog and section opened. Toggling both scenes twice restored their initial state. A visible floating panel ignored clicks and did not activate the app. |
| Reload, close and reopen | Reload replaced the document. Reopening restored the same window and WebKit instance. The renderer acknowledged New Chat. |
| Open an assignment and stop it | With the window closed, the active job appeared in Assignments and Stop Run. Opening it showed the correct prompt. Closing the window again left Stop and Sleep operable. |
| Inspect saved state | One request was interrupted. The provider's late response was absent from saved chat. |

## Why the fix matters

The first J trial timed out waiting for a stopped job. The diagnostic repeat found the saved status was `failed` with the verdict `loop_halted`. Four controlled variants of the menu test failed. A temporary J copy with just the coordinator and presentation changes passed the native probe. The focused checks passed 6 of 6 and the broader cancellation and queue suite passed 34 of 34.

The coordinator now binds the owner's stop to that request. A late completion, cancellation error or loop halt cannot turn the stop into an ordinary success or failure. An unresolved tool effect still needs review. Stop does not roll back an effect that has already happened.

## Repeat

From the same checkout used for the installation, with the desktop unlocked and the development environment active, run the following command.

```sh
python3 -B dev/scripts/check_installed_menu.py --root "$PWD" --venv "$HOME/.jaeger/venv" --cache "$HOME/.cache/jaeger/web"
```

The [driver](../scripts/check_installed_menu.py) builds a signed test app with a unique ID, disposable WebKit data, a background window and a brief floating scene. The [Swift probe](../tests/macos/InstalledMenuProbe.swift) dispatches real menu actions programmatically. The hosted macOS job also requests two launches of the ordinary build and the controls checks. That CI job, manual pointer and keyboard use, sleep and wake, multiple monitors, and sustained real-model activity remain unverified here.
