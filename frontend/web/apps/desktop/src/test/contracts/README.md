These test fixtures capture the compatibility contract of [Hermes Agent v1.0.0](https://github.com/NousResearch/hermes-agent/tree/2e0157dd930767521e3f9ed1a7f61a7b59a0576d), pinned at `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`. Copyright 2025 Nous Research. See the [MIT license](../../../../../LICENSE).

- `desktop-actions.json` contains the complete action enum for `hermes.desktop.action_use` in `hermes_cli/observability/schemas/hermes.shared_metrics.v4.schema.json`.
- `relay-budget.txt` contains the literal lock wait from `hermes_cli/config_defaults.py` and three timeout and attempt constants from `bots/relay.py`.

Refresh these values from the pinned backend when upgrading the protocol. Keep them independent from the frontend constants under test.
