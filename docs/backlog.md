# Backlog

Carried from M0 spikes. Move items into issues once the repo is on GitHub.

## M1 — data & core skeleton

- [ ] **Parcels provider — public-owner matching.** Word-boundary regex; exclude
      `ESTATE OF`, `LLC`, `INC`, `CORP` before matching. Regression cases from spike 001:
      "RIOS LAURA E ESTATE OF", "BROWN JASON D & MARINEUSA P", "GUAMAN CASTRO MARIA TRANSITO",
      "MUSARA USA LLC" → private; "SPRINGFIELD CITY OF", "SYR HOUSING AUTHORITY",
      "PEOPLE OF THE STATE OF NY" → public. (0004)
- [ ] **Parcels provider — occupancy flag.** Residential use code × building footprint
      ≥40 m² (≥50% of the building on the parcel); expose `is_occupied_housing`. Needs the
      buildings provider. (D3 criterion 4)
- [ ] **Parcels provider — MassGIS non-fee polygons.** Only 81.8% of Springfield building
      area falls in FEE parcels vs 99.5% in Syracuse; check whether ROW/condo/`POLY_TYPE`
      handling drops real parcels.
- [ ] **Parks provider — explicit definition.** Include `leisure=park|garden|nature_reserve|
      recreation_ground|playground`; exclude `landuse=grass`; report ParkServe vs OSM
      disagreement in provenance rather than silently picking the larger. (0004)
- [ ] **ArcGIS pagination** — keep the spike's rule: always paginate, stable `orderByFields`,
      warn on `max_pages` truncation.
- [ ] **Endpoint fallbacks** — Overpass three-mirror rotation; MassGIS legacy host has a bad
      TLS cert, use the ArcGIS Online service.
- [ ] **Provenance** — every provider returns `positional_accuracy_m` (MA 3 m, NY 5 m,
      parks 10 m) and a provenance record.
- [ ] `describe_community` CLI end-to-end for Springfield North End (M1 exit).

## M2 — analysis

- [ ] Network walk-sheds; replace all Euclidean 400 m figures ("at best" until then).
- [ ] pandana vs networkx for walk-sheds (pandana needs macOS 15+ on Apple Silicon — 0005).
- [ ] Decide displacement risk as criterion 7 (see `criteria-spec.md`).
- [ ] Publish D3.

## Before M3 — platform

- [ ] Re-run `scripts/qgis_env_check.py` on QGIS 4.2 LTR and Windows/OSGeo4W. (0006)
- [ ] Turn `scripts/install_qgis_deps.sh` into a first-run installer inside `hcd-qgis`,
      pinned against the running QGIS's bundled versions. (0005)
- [ ] Report QGIS 3.44.14 macOS pydantic / pydantic-core mismatch upstream. (0005)

## Housekeeping

- [ ] Revoke and regenerate the old Gemini and Census keys (SOW App. C) before any push.
