# 0009 · Scope v0.2: the plugin is a greenspace *zone designer*; scoring is an input

**Status:** accepted · **Date:** 2026-10-18 · **Amends:** SOW §4.6, §7, §8 (M2–M3)

## Context
Review with Prof. Xun (2026-10-15):
- a sample city is right — **Syracuse confirmed** (0008), studied **within its official
  city limits** rather than the 1.2 km Near Westside circle;
- data layers and **scoring criteria belong to a separate project** of his;
- focus on the **UI**;
- **no code from Chris's project** — his work is inspiration only;
- build a robust system that **delineates zones (polygons) of suitable greenspace**;
- the scoring project will deliver **a raster of suitable areas, as polygons**;
- target UI is the **QGIS plugin**;
- working UI with sample data at the next meeting.

## Decision
1. HCD's core is a **zone delineation engine** (`hcd_core.engine.zoning`):
   suitability (raster *or* polygons, score in 0–1) ∩ eligible land (ReZone district ∩
   criterion-4 acquirability) − buildings + setback − existing parks → morphological
   cleaning → **validation gate** → ranking against a target.
2. Suitability is an **input contract**, not ours to define: a GeoTIFF band or a polygon
   layer with a numeric `score` (any range; min–max normalised if not in 0–1). Until the
   scoring project delivers, `placeholder.py` builds a clearly labelled stand-in.
3. **Zoning = City of Syracuse ReZone districts** (2024-12-17 parcels service), joined
   onto M1 parcels by representative point. Used as an eligibility filter and as a zone
   attribute.
4. The validation gate is public (`validate_zones`) so **hand-edited and hand-drawn
   zones are re-checked by the same rules** — this replaces the Chris editing bridge.
5. Study areas may be an **administrative boundary** (`StudyArea.boundary_file`); the
   sample is `syracuse_city` — City of Syracuse `City_Limits` service (66.4 km²,
   2020 pop. 148,620). Every provider already fetches against `sa.polygon`/`sa.bbox`,
   so no provider changed. Circle areas keep their cache fingerprints.
6. M2 six-criterion scoring and D3 publication are **handed off**. M1 providers are
   frozen as the sample-data generator.

## Gate (defaults; all adjustable in the dock)
| Rule | Default | Source |
|---|---|---|
| minimum zone size | 0.5 ha | 0007 |
| minimum width (`buffer(-w/2)` non-empty) | 15 m | provisional |
| compactness (Polsby–Popper) | ≥ 0.15 | provisional |
| building overlap | ≤ 1 m² (after 3 m setback carve) | criterion 4 |
| existing-park overlap | ≤ 5 % | — |
| eligible district, inside study area, valid polygon, no zone–zone overlap | — | — |

## Consequences
- `hcd-qgis` is no longer "empty until M3": the dock ships now (v0.1.0, experimental).
- Backlog items for criteria 1–6 move to the scoring project; keep only what the
  delineation engine consumes.
- Open: the scoring raster's resolution, CRS and score semantics (probability? class?);
  whether OS-zoned parcels missing from park data should be excluded by default.
