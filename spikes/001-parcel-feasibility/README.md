# Spike 001 — Parcel & layer feasibility

**Status:** open
**Time box:** one afternoon
**Question:** Can parcels, buildings, roads, existing parks, and block-group
demographics actually be assembled for a real candidate community from free sources?
**Risk under test:** R1 — parcel data availability (SOW §9), the highest-risk assumption
in the Tier 2 design.

## Why this exists

Tier 2 (SOW §3) is the whole Year 1 focus, and every one of its methods —
candidate-parcel generation, criterion 4 acquisition feasibility, parcel snapping and
dissolve in §4.6 — assumes a parcel fabric with ownership and assessed value. If that
assumption is wrong, the plan changes in week one instead of month four, and the
conversation with the professor about a data licence (SOW §10 Q7) happens while it is
still cheap.

## Candidates

| City | Parcel backend | Why |
|---|---|---|
| Springfield, MA — North End (Brightwood / Memorial Square) | MassGIS Level 3 standardised assessors' parcels | Statewide uniform schema; ~30% poverty; severe heat island; severed from the river by I-91; active EJ organisations |
| Syracuse, NY — Near Westside / Southwest | NYS Tax Parcels Public (Onondaga participates) | Among the highest concentrated-poverty tracts in the US; live planning demand from the I-81 viaduct removal |

Hanover was a fine roundabout test case and is a bad greenspace one — small, affluent,
already leafy, no measurable deficit to find. Both cities above were also chosen because
their states run a standardised statewide parcel aggregator: if Tier 2 does not work
here, it does not work anywhere on free data.

## Endpoints (verified live, 19 Aug 2026)

| Layer | Endpoint | Notes |
|---|---|---|
| MA parcels | `services1.arcgis.com/hGdibHYSPO59RG1h/…/Massachusetts_Property_Tax_Parcels/FeatureServer/0` | 50 fields; maxRecordCount 2000; pagination supported; Springfield = `TOWN_ID 281` |
| NY parcels | `services6.arcgis.com/EbVsqZ18sv1kVJ3k/…/NYS_Tax_Parcels_Public/FeatureServer/1` | 74 fields; maxRecordCount 1000; `COUNTY_NAME='Onondaga'` returns 181,909 parcels |
| Buildings | `s3://overturemaps-us-west-2/release/2026-07-22.0/theme=buildings` | via DuckDB, bbox push-down, no key |
| Ped network | Overpass, 3 mirrors | same fallback pattern as `OsmService.cs` |
| Parks | ParkServe `server7.tplgis.org/arcgis7/…/ParkServe_Shareable/MapServer/0` + OSM `leisure=*` | cross-checked against each other |
| Demographics | `api.census.gov/data/{2024,2023}/acs/acs5`, block group | 31 variables, key required |
| BG geometry | `www2.census.gov/geo/tiger/TIGER2024/BG/` | joined on GEOID |

## Running it

See the repo [README](../../README.md) for environment setup, then:

```bash
set -a; source .env; set +a
jupyter lab parcel_feasibility_spike.ipynb   # Run → Run All Cells
```

First run takes 5–15 minutes, mostly Overture and Overpass. Everything caches to
`./cache/`, so re-runs are under a minute. Outputs land in `./out/`.

## Deliberate non-goals

- Not a package. Not a prototype of `hcd-core`. Not reusable.
- No optimisation, no geometry synthesis, no scoring model — those are M2/M4.
- The 400 m proximity check is Euclidean, not a network walk-shed. It is an
  intentionally *generous* upper bound on current coverage; the real walk-shed will be
  worse, because both neighbourhoods are severed by interstates.

## When it is done

Write the verdict into `docs/decisions/0004-pilot-selection.md`, then **delete this
directory**. Record specifically:

1. Which city is the pilot, and the attribute completeness that justified it.
2. Whether R1 is retired or escalated.
3. The positional accuracy actually observed → the honest number for the R2 statement.
4. Every endpoint that failed → the retry/mirror/fallback list for M1.
