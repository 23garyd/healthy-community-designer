# Backlog

Carried from M0 spikes. Move items into issues once the repo is on GitHub.

## M1 — data & core skeleton

- [x] **Parcels provider — public-owner matching.** Word-boundary regex; exclude
      `ESTATE OF`, `LLC`, `INC`, `CORP` before matching. Regression cases from spike 001:
      "RIOS LAURA E ESTATE OF", "BROWN JASON D & MARINEUSA P", "GUAMAN CASTRO MARIA TRANSITO",
      "MUSARA USA LLC" → private; "SPRINGFIELD CITY OF", "SYR HOUSING AUTHORITY",
      "PEOPLE OF THE STATE OF NY" → public. (0004)
- [x] **Parcels provider — occupancy flag.** Residential use code × building footprint
      ≥40 m² (≥50% of the building on the parcel); expose `is_occupied_housing`. Needs the
      buildings provider. (D3 criterion 4)
- [ ] **Parcels provider — MassGIS non-fee polygons.** Only 81.8% of Springfield building
      area falls in FEE parcels vs 99.5% in Syracuse; check whether ROW/condo/`POLY_TYPE`
      handling drops real parcels.
- [x] **Parks provider — explicit definition.** Include `leisure=park|garden|nature_reserve|
      recreation_ground|playground`; exclude `landuse=grass`; report ParkServe vs OSM
      disagreement in provenance rather than silently picking the larger. (0004)
- [x] **ArcGIS pagination** — keep the spike's rule: always paginate, stable `orderByFields`,
      warn on `max_pages` truncation.
- [x] **Endpoint fallbacks** — Overpass three-mirror rotation; MassGIS legacy host has a bad
      TLS cert, use the ArcGIS Online service.
- [x] **Provenance** — every provider returns `positional_accuracy_m` (MA 3 m, NY 5 m,
      parks 10 m) and a provenance record.
- [x] `describe_community` + `hcd describe` implemented; offline test suite green.
- [ ] **Overture buildings over S3 are slow** (full-release footer scan: >3 min in the
      Cowork VM). The pinned 2026-07-22.0 release was retired upstream; the provider now
      falls back to the newest release and records it. Consider a per-release file index.
- [x] **M1 exit — live run.** `hcd describe "Springfield, MA"` ran end-to-end with all
      layers on 2026-09-28 (Gary's Mac). It exposed three criterion-4 gaps, now fixed:
      existing parks counted as acquirable, in-use public facilities counted as
      acquirable, and MassGIS 970 (housing authority) was not treated as housing.
- [ ] Re-run after the parcels v2 fix and commit `sf.json` to `docs/decisions/evidence/`.
- [ ] Confirm the new criterion 4 exclusions 4 (unbuilt) and 5 (not already a park) in
      `criteria-spec.md` before D3 is published.
- [ ] Verify pyarrow is bundled with QGIS 3.44 (add to `scripts/qgis_env_check.py`); the
      cache falls back to pickle without it.
- [x] Assemblies — `engine/geometry/assemble.py`; `sites` layer in `hcd describe`.
- [x] **0008 accepted** — pilot is Syracuse; Springfield is the M6 validation site.
- [ ] NYS `USED_AS_DESC` is empty for most Syracuse parcels — map `PROP_CLASS` to a
      description table so reports are readable.
- [ ] Syracuse ped network came from a stale mirror (OSM base 2026-07-28); consider
      refusing mirror data older than N days, or re-fetching when the primary recovers.
- [ ] Place-name resolution beyond configured pilot sites (geocode → study area needs a
      verified parcel backend per state; fail closed until then).

## M2 — analysis

- [x] Criterion 1 park floor: 0.5 ha (0007).
- [ ] Re-check 0008's need comparison with network walk-sheds.

- [ ] Network walk-sheds; replace all Euclidean 400 m figures ("at best" until then).
- [ ] pandana vs networkx for walk-sheds (pandana needs macOS 15+ on Apple Silicon — 0005).
- [ ] Decide displacement risk as criterion 7 (see `criteria-spec.md`).
- [ ] Publish D3.

## Before M3 — platform

- [ ] Re-run `scripts/qgis_env_check.py` on QGIS 4.2 LTR and Windows/OSGeo4W. (0006)
- [ ] Turn `scripts/install_qgis_deps.sh` into a first-run installer inside `hcd-qgis`,
      pinned against the running QGIS's bundled versions. (0005)
- [ ] Report QGIS 3.44.14 macOS pydantic / pydantic-core mismatch upstream. (0005)

## After the November 2026 review (SOW v0.3 plan)

- [x] **Community study area** — census tracts / boundary layer; Near Westside preset
      (0011).
- [x] **Wizard UI** — one page per step, Back / Next, gated Next (0011).
- [x] Keep all dock settings in one state object (`hcd_qgis/settings.py`); exports carry
      it and *Reuse settings from an export…* reloads it.
- [x] Access measure without a size floor: park area within 400 m (0012).
- [x] Park setback from the road right-of-way (parcel edges facing a street) (0013).
- [x] `absorb_small_zones` (0013). No effect on the Syracuse sample: small zones are
      isolated lots. User-directed merges belong in the edit step.
- [ ] Confirm the road setback distance (3 m provisional) with Prof. Xun. (0013)
- [ ] Two-stage suitability: rule tree (eligibility) → weighted average (score).
- [x] Edit agent: typed edit operations → QGIS Processing script per proposal, shown
      and checked before Apply; `revise_proposal`; search-settings proposals (0015).
- [ ] Run the new headless QGIS tests (script via real Processing, settings re-run) on the
      Mac, and the 4 new evals with the API key. (0015)
- [ ] Undo for an applied proposal (today: revise it, or start a new conversation).
- [ ] Data-quality checks per community (now measured for the whole city).

## Housekeeping

- [ ] Revoke and regenerate the old Gemini and Census keys (SOW App. C) before any push.
