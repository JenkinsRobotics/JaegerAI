# Desktop switching and usage checks

## Run locally

Use a development Python with Playwright and a Chromium headless shell. The Mac preflight performs a fresh full install in a temporary home. It verifies the production assets and runs the browser check without opening a native window.

```sh
driver=$(mktemp -d)/driver
python3 -m venv "$driver"
"$driver/bin/python" -m pip install playwright==1.64.1
"$driver/bin/python" -m playwright install chromium --only-shell
"$driver/bin/python" -B dev/scripts/check_macos_workbench.py --preflight --browser
```

For a previously built installation, supply the installation's Python environment and web cache. The browser driver runs outside the Jaeger environment. The evidence directory must be new.

```sh
"$driver/bin/python" -B dev/scripts/check_workbench_chat.py --switching \
  --venv "$HOME/.jaeger/venv" --cache "$HOME/.cache/jaeger/web" \
  --evidence "$(mktemp -d)/screens"
```

The test uses a temporary home, Gateway state, two Git projects and a separate headless browser context. A loopback Ollama fixture receives the actual model requests, supplies a tool call and waits for the browser to switch tabs before finishing its answer. Clipboard writes are captured in the temporary page. The test never uses a personal model, chat history or clipboard.

## Local results

A Mac run against the rebuilt desktop entry with SHA-256 `e02c927c6a081ef74a275d8fb8c2f2981083e9a90e6e2a1d51729c7e738516db` and the previously installed candidate D Gateway passed the combined check. The hash identifies the entry bundle only. Hosted CI must repeat the checks on the proposed revision.

- Coder, Ops, Researcher, Creator and a temporary custom specialist each restored their active tab, transcript, sidebar selection, header, composer name and draft after reload. The provider received each specialist's instructions. SQLite contained one matching assistant receipt per chat with the correct bot owner. Disabling the custom specialist kept the draft and refused a new turn.
- Alpha and Beta stayed bound to different projects. Returning to a mounted composer by keyboard preserved its caret. A text attachment remained with the selected tab and reached the provider. The Gateway's file reader supplied a separate proof from Alpha.
- A held stream stayed out of the other chat. Before the scroll fix, a growing response moved the reader from 875 to 1,606 pixels. In the corrected run it returned to 875. Selecting text, jumping to the bottom, copying code to the test sink and reopening the chat preserved the response. Rendered output included a table, linked reference, workspace file card and local image. The Activity link returned to the existing Coder conversation.
- A separate click test opened Coder, Ops and Coder from Activity and a pasted local chat link. The correct composer and transcript remained selected after each reload.
- The model picker showed the inherited `qwen3.5:9b` selection. Picking `qwen3.5:4b` in Ops changed that chat alone. Before and after reload, the fixture received `qwen3.5:4b` from Ops and `qwen3.5:9b` from Coder. The check compared the visible choice with each request, the saved chat owner, model metadata and a unique assistant receipt. The Gateway default stayed at `qwen3.5:9b`.

## Usage fixture

The test starts with an empty temporary SQLite ledger, then inserts six dated calls. One call is 110 days old and must be excluded from all windows. Two providers share the same model name. The browser checks each provider's tokens, latency, estimate and call count against fixed expectations, then exercises a simulated HTTP 503 and successful refresh.

| Window | Calls across this Gateway | Estimated USD |
| --- | ---: | ---: |
| 7 days | 2 | 0.125004 |
| 30 days | 3 | 1.875004 |
| 90 days | 5 | 1.875005 |

The ledger has no per-agent attribution or billed amount. A recorded zero may indicate unavailable pricing. These fixture costs do not estimate real provider charges.

## Limits

Both model identifiers came from the same loopback fixture. No inference ran. This check does not establish model quality, provider switching, native WebKit input behavior, physical-device scrolling or the operating system clipboard. The local session adapter lacks per-chat effort and speed settings. Text drafts persist across reload. Cursor checks cover mounted tabs, and staged attachment bytes are bounded to the active browser page. The attachment check covered a text file. Image rendering used a workspace PNG. The browser did not visit the external reference.
