# Nexus settings (owner, full scope)

`Gateway.settings` sends JSON POSTs to `/v1/settings/{operation}` through the existing authenticated gateway. Maximum body 8192 bytes. Success `{ok:true,result}` resolves to `result`; errors `{ok:false,error}` reject. Invalid, unsupported or duplicate fields are refused, not ignored. No credential fields or file paths.

- `read(tab)` sends `{tab}`; `save(tab,patch)` sends `{tab,patch}`. Both return the complete tab. Save merges a nonempty subset.
- `sessions`: `archive_days` 0/30/60/90, `start_view` new/last.
- `appearance`: `theme` system/dark/light, `font_size` integer 12–20 (default 14), `reduced_motion` boolean.
- `notifications`: `sound`, `desktop` booleans. Booleans default false; enumerations default to first listed.
- `action(tab,action,input={})` sends `{tab,action,input}`. Only `backup` supports actions. `export` takes `{}` and returns `{preferences:{appearance,sessions,notifications}}`. After user confirmation, pass that complete object as `import` input; all fields must validate before atomic replacement. Import returns the restored snapshot.

Storage: dedicated `nexus_preferences` row per gateway SQLite database. Preferences only; no runtime archiving, OS permissions, notification delivery or routing changes. UI dispatches `nexus-settings-updated` after appearance saves and imports.
