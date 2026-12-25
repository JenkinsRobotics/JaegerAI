# Nexus group chat: mention badge acceptance

Pending implementation and verification. Use synthetic rooms and test these cases in the composer, delivered transcript and reloaded history.

- [ ] Resolve against the current room's membership. Prefer the structured member reference; for plain text, require an exact, unambiguous public handle. Never infer identity from color, display name or an internal ID alone.
- [ ] Given member ID `default`, handle `hermes`, and display name `Hermes`, render a resolved mention as `@Hermes`, not `@default`. Bare `@default` stays plain unless independently registered as a public handle. Verify typed, autocomplete and agent-authored mentions agree.
- [ ] Unknown, ambiguous or out-of-room references, email addresses, partial matches and code remain plain. Never relink a stale structured reference to a different member who reused the handle. Rendering never dispatches, notifies or rewrites the original message.
- [ ] Use a tinted inline box with a visible non-color cue (e.g. outline), legible public handle and at least 4.5:1 text contrast on the composited background in both themes. Verify forced colors and 200% zoom without clipping on mobile and desktop.
- [ ] Check in Safari with VoiceOver that the public name is announced once, not the internal ID. If interactive, use a native link or button, visible focus, keyboard activation and touch; confirm the profile belongs to the resolved member. Noninteractive badges must not add tab stops.

Record resolver test results, light/dark screenshots, measured contrast and manual accessibility results against the tested revision. Record unavailable checks as unverified. A recognized badge is not a delivery receipt.
