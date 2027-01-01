# Jaeger Curated Plugin Catalog

Modeled on Hermes Agent's `plugin-catalog/` policy:

- One YAML file per plugin under `entries/<plugin-id>.yaml`.
- Every entry pins an exact `version` and deterministic directory `sha256`.
- Only entries with `review_status: reviewed` and an allowed permissive SPDX license
  (blocking AGPL, GPL any version, unlicensed, and unknown licenses) pass `PluginCatalogGate`.
- `removed.yaml` is the permanent kill list; listed IDs are refused on install, update, and load.
