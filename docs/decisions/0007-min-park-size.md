# 0007 · Minimum park size for access and supply: 0.5 ha

**Status:** accepted (Gary, 2026-09-28) · **Source:** 0004 addendum, criteria-spec criterion 1

## Context
Euclidean 400 m access in both pilot areas saturates if every mapped `leisure=*` polygon
counts (Springfield 94%, Syracuse 100%): tot-lots and community gardens are everywhere.
The result is driven by the size floor more than by anything else.

| Floor | Springfield | Syracuse |
|---|---|---|
| any | 94.4% | 99.9% |
| 0.1 ha | 93.3% | 95.6% |
| **0.5 ha** | **93.3%** | **57.9%** |
| 2 ha | 69.6% | 15.5% |

## Decision
`hcd_core.params.MIN_PARK_HA = 0.5`. A park counts toward access (criterion 1) only if
its dissolved footprint is ≥0.5 ha, and an assembled acquirable site counts as supply
only if it is ≥0.5 ha. Any-size coverage and 0.1 / 2 ha counts are still reported.

## Consequences
- Excludes tot-lots and gardens; keeps small neighbourhood parks.
- At this floor OSM and ParkServe agree closely in Syracuse (57.9% vs 52.2%), where they
  disagree by 52% on total area — the disagreement is mostly small polygons.
- Revisit with network walk-sheds (M2); the floor may interact with walk distance.

## Addendum (2026-11-03)
The zone designer's before/after access figure no longer uses this floor. It reports
park area within reach, with parks of any size (0012). The floor still applies to the M1
`hcd describe` coverage report and to candidate-site supply.
