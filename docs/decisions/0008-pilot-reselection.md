# 0008 · Pilot re-selection on corrected measures

**Status:** accepted (Gary, 2026-09-28) — **pilot is Syracuse, NY — Near Westside**
**Supersedes:** the pilot choice and "Why Springfield" section of 0004

## Context
0004 chose Springfield on "more need". The M1 data layer re-measured both sites with
(a) block groups clipped to the study circle, (b) parks fetched 800 m beyond it,
(c) criterion 4 exclusions (occupied housing incl. housing-authority stock, built
parcels, existing parks and protected open space), and (d) the 0.5 ha floor (0007).

## Evidence (`evidence/0008-m1-compare.json`, full `hcd describe` runs)

| | Springfield North End | Syracuse Near Westside |
|---|---|---|
| **Need** — within 400 m of a ≥0.5 ha park (upper bound) | 93.3% | **57.9%** |
| residents outside, at least | 689 | **4,591** |
| poverty / no vehicle / renter | 26% / 19% / 54% | **38% / 33% / 71%** |
| **Supply** — acquirable parcels | 181 · 14.0 ha | **817 · 44.4 ha** |
| assembled sites ≥0.1 ha / ≥0.5 ha | 30 / 4 | **116 / 9** |
| area in sites ≥0.5 ha | 4.6 ha | **9.5 ha** |
| **Data** — OSM vs ParkServe park area | **7% (pass)** | 52% (fails 50% gate) |
| parks coverage at 0.5 ha floor, OSM vs ParkServe | 93.3% / 93.0% | 57.9% / 52.2% |

## Options
1. **Switch the pilot to Syracuse** (Springfield becomes the M6 second site). Syracuse
   leads on need and supply. Its parks-layer failure is on total area, largely small
   polygons; at the 0.5 ha floor the two sources agree within 6 points. The I-81
   viaduct removal gives live planning demand.
2. **Keep Springfield.** Cleaner data, but ~700 people outside access at best: a
   "+10% greenspace" demo would have little deficit to fix and only 4 sites ≥0.5 ha.

## Decision
Option 1. **Year 1 pilot: Syracuse, NY — Near Westside / Southwest.** Springfield, MA —
North End becomes the M6 validation second site.

**Condition:** re-check the need comparison with M2 network walk-sheds (I-91 and I-81
both sever networks, so both figures will drop). If walk-sheds reverse it, re-open this.

## Consequences
- Syracuse's parks layer is the known weakness: report OSM and ParkServe side by side and
  keep the 0.5 ha floor (0007), at which they agree within 6 points.
- NYS `USED_AS_DESC` is mostly empty — map `PROP_CLASS` to descriptions before reports.
- 0004 is superseded in part; its R1 finding (statewide aggregators, no commercial
  licence) and the Syracuse endpoints/accuracy (±5 m) are unaffected.
- The SOW's pilot references and the I-81 viaduct removal context now apply directly.
