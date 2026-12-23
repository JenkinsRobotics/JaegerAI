# Provenance — `jaeger-worldview` Extension

`packages/jaeger-worldview` is a modular JaegerAI extension derived from the upstream WorldView geospatial globe project and adapted into JaegerAI's Gateway-owned extension architecture.

## Upstream Attribution

- **Upstream Repository:** https://github.com/kevtoe/worldview
- **Upstream Synced Revision:** `db607a44f15c037fefc4969a7fd607d7f625c171` (`db607a44`)
- **Upstream License:** MIT License (`LICENSE`, added in upstream commit `afcf404`)
- **Upstream Copyright:** `Copyright (c) 2026 Kevin (Khoa) To`
- **Local Staging Reference:** `/Users/matthewjenkins/Documents/Ai  work /ares-worldview`

## Component Origin Matrix

| Component | Origin | Notes |
| --- | --- | --- |
| Geographic seismic event concept, globe selection interaction, layer toggle semantics, and MIT license | Upstream `kevtoe/worldview` (`db607a44`) | Preserved under MIT License with required copyright attribution to Kevin (Khoa) To. |
| Typed Gateway domain schema (`schema.py`), offline fixture provider (`providers.py`), per-session state & command lifecycle (`service.py`) | Modified / Original JaegerAI extension layer | Gateway-owned state, strict validation, honest freshness/provenance fields, zero unauthorized live external requests. |
| Nexus Workbench pane (`frontend/nexus/src/worldview/`) & swappable `GlobeRenderer` (`ThreeGlobeRenderer.ts`) | Modified / Original JaegerAI UI adapter | React 18 compatible Three.js initial renderer behind a swappable `GlobeRenderer` interface so CesiumJS can be plugged in later without rewriting Gateway or UI contracts. |

## Data & Imagery Attribution

- **Initial Vertical Slice (`FixtureSeismicProvider`):** Deterministic, offline-only synthetic/fixture seismic records clearly marked `is_fixture: true` and `Fixture Data — Not Live`. No live external APIs, paid imagery, or automatic map tile downloads are performed.
- **Globe Surface:** Procedural offline vector sphere, latitude/longitude graticule, and simplified continental reference outline generated locally in `ThreeGlobeRenderer.ts` with zero third-party tile or imagery requests.
- **Future Live Providers:** Any future public or commercial feed (e.g., USGS Earthquake Hazards GeoJSON, Cesium Ion, Google Photorealistic 3D Tiles) must be explicitly opted in, carry feed-specific terms/attribution, and preserve source provenance fields.
