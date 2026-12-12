# Local MCP and skill acceptance

A Mac run of `dev/scripts/check_workbench_extensions.py` against the installed candidate J (tree `cd7d88475f99037e3ec3bdb55b4cb9ca7307f87e`, MCP SDK 2.3.0) passed **23 of 33** checks. A separate copy of that tree with the four runtime files below updated passed **33 of 33**. The same installed Python environment served both runs. The fresh K installation then passed all 33 checks using its own Python and SDK 2.3.0, including a second restart after removal.

| Stage | Installed J | Updated copy | Observed behavior in J |
| --- | ---: | ---: | --- |
| Discovery and first calls | 14/18 | 18/18 | The required argument and destructive annotation disappeared. An incomplete request reached the fixture, and the Gateway marked a protocol error successful. |
| Restart and changes | 8/13 | 13/13 | Reload left stale tools callable. Disabling kept a live connection, re-enabling lost its command, and removal left the catalog entry. |
| Second restart | 1/2 | 2/2 | Cached discovery still returned tools from the removed server. |

The updated Gateway registered `mcp__workbench_check__echo` with source `mcp:workbench_check`. The fixture changed the required key from `tag` to `label` and sent `notifications/tools/list_changed`. An explicit reload replaced both the schema and the old tool list. A saved handler from the earlier catalog could no longer dispatch. The fixture's own dispatch count confirmed that missing arguments, an owner denial and a read-only restriction stopped calls before they reached the child process. A generated marker appeared as `********` on both successful and failed responses.

The skill test saved a validated workspace procedure, checked its source and safety verdict, searched for it, and loaded its exact Markdown. It rejected an unapproved save, duplicate creation and an invalid update. The revised procedure survived a fresh Gateway process. The test disabled and restored the loader for a conversation, then deleted only the generated `SKILL.md` and confirmed it stayed gone after restart.

## Repeat

Use a full installation with the MCP dependency. The command exits nonzero if any check fails. Its JSON output contains check names and booleans.

```sh
"${JAEGER_VENV:-$HOME/.jaeger/venv}/bin/python" -I -B dev/scripts/check_workbench_extensions.py
```

Add `--source` to use the checkout's Gateway, MCP and tools packages. The comparison above changed only these files in a disposable copy of J.

- `packages/jaeger-mcp/src/jaeger_mcp/client.py`
- `packages/jaeger-mcp/src/jaeger_mcp/registry.py`
- `packages/jaeger-tools/src/jaeger_tools/registry.py`
- `packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/mcp_registry_service.py`

The focused Python suite passed **22/22 on each of MCP SDK 1.30.0 and 2.3.0**. It included old and new field names, pagination, a schema change during approval, peer preservation and both supported configuration layouts.

## Limits

The harness starts three isolated Gateway processes in workbench mode and uses a loopback HTTP client, the real tool registry and a local stdio peer. It supplies approval decisions through a test callback. The workbench leaves integrations off on startup, so the check explicitly reconnects after restart. A skill is procedure data. The test covers conversation-level tool controls and manual file removal. It leaves desktop controls, persistent per-skill switches, remote transports, OAuth, actual model selection and live user approval unverified.
