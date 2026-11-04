# 0013 · Road setback from the right-of-way, and merging small zones

**Status:** accepted · **Date:** 2026-11-03 · **Source:** Prof. Xun's November review
("park should have setback from road line"; "include smaller rejected into larger one")

## Road setback
**The right-of-way is the land between parcels.** In a parcel fabric, streets belong to no
parcel, so "the parcel edges that face a street" are the edges of that space. No road
layer is needed, and the line is the legal edge of the street, not its centreline.
Gaps under 2 m between parcels are survey slivers and are closed. Only land inside the
study area can be right-of-way; beyond it the package has no parcels.

- **Engine:** zones are carved back by `ZoneParams.road_setback_m` (default **3 m**,
  provisional) from that edge, at the same step as building setbacks. The gate then
  re-checks minimum size, so a setback can push a small zone under it.
- **Gate:** hand-edited zones that reach into the setback band fail with "within N m of
  the street".
- **Checked visually** on the Near Westside: setbacks follow street frontages, not the
  lot lines between neighbouring parcels.

## Merging small zones
`absorb_small_zones` runs after cleaning. Each zone below the minimum size is merged into
the nearest larger zone within `ZoneParams.absorb_gap_m` (default 10 m). The two are
joined by a bridge (a closing of the pair, kept only near the gap). The bridge may use
eligible land only, never a building with its setback, and never the street with its
setback. **A zone is never merged across a street.** Zones record how many small zones
they absorbed (`n_absorbed`).

**Finding: on the Syracuse sample, nothing merges.** Defaults, Near Westside and the whole
city, even at 40 m:
- the "too small" zones are separate vacant lots. Their median distance to the nearest
  larger zone is about 120 m (Near Westside) to 220 m (city);
- the few within 25 m are across a street.

The engine already joins neighbouring eligible lots before carving, so automatic merging
only matters when suitability or smoothing splits a site. Merges that need land that is
not eligible (a yard, across a street) are a judgement call. They belong in the
user-directed editing step, not in an automatic rule.

## Measured (threshold 0.30, min zone 0.2 ha)
| Road setback | Near Westside | Whole city |
|---|---|---|
| 0 m | 10 zones, 2.79 ha | 75 zones, 51.0 ha |
| **3 m (default)** | **9 zones, 2.36 ha** | **68 zones, 47.4 ha** |
| 5 m | 6 zones, 1.62 ha | — |

## Open
- Setback distance: confirm with Prof. Xun.
- Should merges be allowed across non-acquirable land, with the user's say-so?
