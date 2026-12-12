# Workbench privacy checks

## Evidence

The read-only J candidate (base `294a19f32`, staged tree identified by SHA-256 of `git ls-files --stage` beginning `6d5ede998dbf4f36`) failed 9 of 14 tests in `dev/tests/test_workbench_privacy_wire.py`. The updated development checkout and a second run against the freshly installed K packages each passed all 14. The broader focused run passed 104 tests including the 14, with no skips. The generated prompt snapshot check passed.

A real Gateway sent requests to a deterministic OpenAI-compatible HTTP server on loopback. Each test used a fresh home, SQLite state, synthetic markers and no provider account. The fixture restricted Python DNS lookups and TCP connections to its ephemeral local endpoints and checked every recorded provider endpoint and model ID.

| Surface | Observation |
| --- | --- |
| C07 · Model access | In J an unrelated chat's first request was clean. After the model searched transcripts, the next provider request contained the earlier offline chat's marker. Default search, an explicit foreign ID, nested dispatch, another chat in the same workspace and session titles all exposed data. |
| C07 · Corrected boundary | Search and reset now use the active chat. Cross-chat list and delete stay in owner controls. Direct and wrapped searches still find the active transcript. Permission filtering also covers tool discovery and promotions. Both autonomous and assigned workers were tested against the local provider and denied transcript and owner memory tools. |
| C07 · Memory | Owner-saved facts intentionally cross owner chats. A separate character without owner access received neither facts nor shared lessons. One opted-in lesson appeared on the wire, a second private lesson stayed absent, and revocation removed the shared lesson from the next turn while preserving the owner's review entry. |
| C07 · Views | Checked an unrelated chat's history, export, event replay and task metadata, a generated summary, local menu, journal, Soul, recent events, captured logs, notification labels and public health for markers. Anonymous requests under strict auth received 401 for private routes. Explicit owner access to source history still worked. |
| D06 · Offline request | The Gateway read a file, wrote a receipt in the selected project and recalled prior chat context. It denied a sibling read, remote model selection and offline steering. No unexpected provider endpoint, embedding request or other Python TCP destination was observed. |

## Limits

This covers the portable Gateway and recorded requests. It does not certify the installed desktop app, rendered UI, all logs, production providers, operating-system egress, arbitrary plugins, shell access, or every delegate integration. Notification testing stopped at a local capture sink. Offline mode constrains a turn. Opt-in changes control future recall and do not erase past transcript copies. The provider returned scripted responses and did not echo a shared lesson into chat history. A local provider's own downstream connections remain outside this test.

Run `python -B -m pytest -p no:cacheprovider -q dev/tests/test_workbench_privacy_wire.py` in the project test environment with loopback available.
