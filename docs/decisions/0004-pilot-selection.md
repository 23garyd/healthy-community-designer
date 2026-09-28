# 0004 · Year 1 pilot: Springfield, MA — North End; R1 retired conditionally

**Status:** superseded in part by [0008](0008-pilot-reselection.md) (pilot is now
Syracuse); R1 finding stands · **Date:** 2026-08-20, verified 2026-09-28 · **Source:** SOW §3, §6, §9 (R1, R2, R7), §10 Q7
**Evidence:** spike 001 (`out/results.json`, `out/scorecard.csv`, `out/verify_outputs.json`) —
spike deleted after this record; outputs summarised below. Endpoint notes live in the
project space (`Spike001_ParcelFeasibility_Endpoints.md`).

## Context
Tier 2 assumes a parcel fabric with owner, assessed value and land use (R1, the
highest-risk assumption). Two candidates in states with a standardised statewide parcel
aggregator were tested against go/no-go criteria fixed before the run.

## Result

| | Springfield, MA (North End) | Syracuse, NY (Near Westside) |
|---|---|---|
| Parcels | PASS (2,770; ±3 m) | PASS (3,683; ±5 m) |
| Buildings / ped network / demographics | PASS / PASS / PASS | PASS / PASS / PASS |
| Parks | PASS (ParkServe vs OSM 10% apart) | **PARTIAL** (61% apart) |
| Pocket-park assemblies ≥0.1 ha | 60 (59 excl. occupied housing) | 214 (203) |
| Neighbourhood assemblies ≥2 ha | 3 (3) | 9 (7) |
| Pop. within 400 m of a park, Euclidean upper bound | 69.0% (68.8% parks-only) | 79.7% (75.5% parks-only) |
| Overall | **VIABLE** | MARGINAL |

## Decision
1. **Springfield North End is the Year 1 pilot.** Syracuse Near Westside is the M6
   validation second site.
2. **R1 is retired for the pilot, conditionally** — *for states operating a standardised
   statewide parcel aggregator* (MassGIS L3, NYS Tax Parcels Public). A third state
   re-opens R1 in full.
3. **SOW §10 Q7:** Year 1 designs around free sources; no parcel licence needed to reach M4.
4. **R2 accuracy statement** uses observed positional accuracy: ±3 m (MA), ±5 m (NY).

## Why Springfield
The cities split along need vs supply (SOW §6 reports these separately). Springfield has
more need — ~31% of residents outside a 400 m park buffer vs ~24% in Syracuse on the
parks-only definition — and passed every core layer. Syracuse has more supply (214
assemblies), but need is the scarcer input: abundant land with a thin deficit makes an
indefensible demo.

## Verification (2026-09-28)
- **Datum alignment:** no systematic parcel/building offset (best-fit shift ≤1.4 m,
  0.0 pt containment gain). Assembly counts stand.
- **Syracuse parks:** the failing layer. The run used OSM (larger) including
  `landuse=grass`/`pitch`; parks-only coverage is 75.5%, widening Springfield's lead.
- **Acquirable filter:** 3.3% (MA) / 2.5% (NY) of "acquirable" parcels are occupied
  housing, incl. 11 Syracuse Housing Authority parcels. The public-owner substring
  heuristic misfires on "ESTATE OF" (`state of`), "…USA LLC" (`usa`), "TRANSITO"
  (`transit`): 9/73 MA and 10/194 NY public flags are private.
- **Displacement proxy:** block-group renter share retrieved at 100% coverage in both
  cities (median 66% / 70%) — R7 is measurable at the needed resolution.

## Consequences (carried into M1/M2 — see `docs/backlog.md`)
- Parcels provider: word-boundary owner matching, exclude decedent estates / LLCs.
- Parks provider: explicit park definition; report ParkServe/OSM disagreement.
- D3 criterion 4: explicit occupancy exclusion before M2 (done in `docs/criteria-spec.md`).
- All proximity figures quoted as "at best" until network walk-sheds exist (I-91 / I-81).

## Addendum — M1 re-measurement (2026-09-28) · ⚠️ "Why Springfield" needs review

**Status of this addendum:** finding recorded; the decision above is *not* changed here.
Re-open it before M2 work is committed to one site.

**Follow-up:** park floor set to 0.5 ha in [0007](0007-min-park-size.md); the full
comparison and options are in [0008](0008-pilot-reselection.md) (proposed).

The first `hcd-core` run (`describe_community`, buildings excluded) re-measured park
access with two corrections to the spike's method:

1. **Block groups clipped to the study circle.** The spike weighted *whole* intersecting
   block groups — ~52% of their area lies outside the 1.2 km circle, where no parks had
   been fetched — so those residents were counted as unserved. Population is now
   apportioned by area inside the circle.
2. **Parks fetched 800 m beyond the circle,** so edge residents are credited with parks
   just outside it.

Euclidean 400 m coverage, upper bound, by minimum park size (dissolved polygons):

| Parks counted | Springfield OSM | Springfield ParkServe | Syracuse OSM | Syracuse ParkServe |
|---|---|---|---|---|
| any size | 94.4% | 94.1% | 99.9% | 85.2% |
| ≥ 0.1 ha (pocket) | 93.3% | 94.1% | 95.6% | 85.2% |
| ≥ 0.5 ha | 93.3% | 93.0% | 57.9% | 52.2% |
| ≥ 2 ha (neighbourhood) | 69.6% | 73.0% | 15.5% | 9.7% |

Reproducing the spike's method on the same data gives 68.2% / 69.2% for Springfield, so
the 69.0% above was the edge artefact, not a deficit.

Population-weighted vulnerability (ACS 2020–2024, intersecting block groups):

| | Springfield | Syracuse |
|---|---|---|
| poverty | 26.1% | 37.7% |
| no vehicle | 19.1% | 33.0% |
| renter (R7 proxy) | 53.8% | 71.3% |

**What this means for the decision:** the "Springfield has more need" premise does not
survive the corrected method. With any meaningful park-size floor, Syracuse is much further
from access and scores worse on every vulnerability indicator. Its supply advantage (214
vs 60 assemblies) is unchanged. Springfield's advantages still stand: its parks layer
passes (OSM/ParkServe disagree by 7%, while Syracuse is at 52% and fails the ≤50% gate),
and it passes all four core layers.

Recommended before M2: decide the park-size floor for criterion 1 (it drives the result
more than anything else here), then re-run with network walk-sheds and choose the site
again. Evidence: `evidence/0004-m1-profile-*.json`.
