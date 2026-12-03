# 1.0.5 to 1.0.7 UI migration parity

This checklist compares the released 1.0.5 Nexus behavior with the Agent-based
Studio introduced in 1.0.6. It is a behavior checklist, not a claim that the old
and new shells share an implementation.

## Restored for 1.0.7

| 1.0.5 behavior | 1.0.6 regression | 1.0.7 path | Regression evidence |
| --- | --- | --- | --- |
| A model-requested avatar move such as `jump` reaches the visible avatar | Studio consumed `avatar.action` events without forwarding them to its selected body | `GatewayRuntime` forwards emotion, move, gesture and clip controls to the active Studio avatar | `test_gateway_avatar_actions_reach_the_selected_studio_body` |
| The learning Spelling Coach can be enabled in chat, explains corrections, fixes one/all, ignores words and teaches the macOS dictionary | The backend survived under Nexus, but Studio had no routes or composer UI | Studio exposes the existing local checker through `/api/spellcheck*` and owns a new `SpellingCoach` composer component | backend route test, frontend component test, macOS checker tests, product browser test |
| A character with multiple renderings visibly exposes each look | The new gallery activated only the default look from its card, making alternate 2D/3D looks easy to miss | Character cards show and directly activate every classified 2D, 3D or LED look | `packs-ui.test.tsx` and `migration-parity.spec.ts` verify Truth's 2D card and 3D rig |

The fixes compose with the current `dev` branch and do not revert the 1.0.7
Office, Gateway-backed Goals/Tasks/Files, chat-history, permissions or launcher work.

## Additional parity restored

- Studio chat exposes Gateway-owned conversation checkpoints, manual smart refresh,
  jump-to-turn navigation, and per-message pinning that survives reload.
- The empty composer can offer a next prompt via the Gateway's model routes.
  The owner can toggle suggestions or insert one without sending it.
- Chat can preview clipboard text before inserting it and stage JPEG/PNG images
  by file picker, paste, or drag and drop. Image turns are submitted through the
  existing Operator and Gateway when the current turn finishes.

Truth's personal 3D pack does not advertise a jump action. Vita's renderer
accepts the Gateway's normalized `hop` action. This change does not modify
personal packs or claim every representation supports the same moves.

## Current verification

- Studio frontend: 79 unit/component tests passed; TypeScript and production builds passed.
- Studio adapter: 14 tests passed.
- macOS spelling backend: 6 tests passed with the system language service available.
- Isolated real Gateway/Operator product browser suite: 9 tests passed at desktop,
  tablet and phone widths. No installed runtime or personal state was modified.
