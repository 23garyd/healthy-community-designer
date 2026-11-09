# 0012 · Access = park area within reach, with no minimum park size

**Status:** accepted (Gary, 2026-11-03) · **Amends:** 0007 for the zone designer's
before/after figure

## Context
0007 set a 0.5 ha floor: a park counted toward "residents within 400 m of a park" only
if it was at least 0.5 ha. Without the floor the measure saturated (Syracuse 99.9 % at
any size), because tot-lots and community gardens are everywhere.

At community scale the floor hid every proposed zone. Near Westside zones are 0.2 to
0.5 ha, so the dock showed **+0 residents** gaining access (0011). Gary asked to remove
the floor. Re-measured (Near Westside = tracts 30, 39, 40; whole city; same runs):

| Rule | Near Westside | Whole city |
|---|---|---|
| ≥ 0.5 ha, existing and new (0007) | 51 % → 51 %, +0 | 64 % → 73 %, +13,630 |
| Any size, existing and new | 100 % → 100 %, +0 (saturated) | 82 % → 92 %, +14,258 |
| Existing ≥ 0.5 ha, new any size | 51 % → 100 %, +3,262 | 64 % → 87 %, +33,132 (overstated) |

Dropping the floor from a yes/no measure either saturates it or compares new and existing
parks by different rules.

## Decision
Replace the yes/no measure with **park area within reach**. For every resident, sum the
area of park land within 400 m (straight line). Report the average over residents before
and after the proposed zones, plus the number of residents who get more park within
reach. **Parks of any size count.** A pocket park adds a little, a large park adds a lot,
and the measure never saturates.

`hcd_core.engine.zoning.impact.access_before_after`:
- residents are spread evenly over each block group's part of the study area on a 10 m
  grid;
- park land is rasterised on the same grid; an FFT disc sum gives park area within reach;
- parks come from the full park layer, which extends 800 m past the study area.

It is pure NumPy and takes about 1 s for the whole city.

## Result (defaults, road setback 3 m)
| | Near Westside | Whole city |
|---|---|---|
| Average park area within 400 m | 1.13 → 1.67 ha (+48 %) | 2.62 → 2.99 ha (+14 %) |
| Residents with more park within reach | 4,934 of 6,597 | 58,002 of 146,634 |

## Consequences
- `params.MIN_PARK_HA` (0.5 ha) still drives the M1 `hcd describe` coverage report and
  candidate-site supply (0007). It no longer affects the dock.
- The measure is still straight-line. Network walk-sheds (M2) would lower every figure
  where highways, rail or the creek cut the street grid.
