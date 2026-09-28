# Greenspace Criteria Specification (D3) — stub

Due at M2. Publishing this as a standalone citable document early is a credibility
asset independent of the software, and it invites the expert critique that will improve
it (SOW §6, R6).

Six criteria, defaults from SOW §6:

| # | Criterion | Weight | Dimension |
|---|---|---|---|
| 1 | Access deficit | 25% | need |
| 2 | Population need & vulnerability | 20% | need |
| 3 | Environmental function | 20% | need |
| 4 | Site availability & acquisition feasibility | 15% | feasibility |
| 5 | Connectivity & network integration | 10% | feasibility |
| 6 | Ecological & design viability | 10% | feasibility |

## Criterion 1 — minimum park size

A park counts toward access only if its dissolved footprint is ≥0.5 ha
([decision 0007](decisions/0007-min-park-size.md)); assembled sites below 0.5 ha are not
counted as supply. Tot-lots and gardens are reported, not counted.

## Criterion 4 — hard exclusions (decided before M2; decision 0004)

A parcel is a candidate for acquisition only if it passes **all** of:

1. **Not occupied housing.** Exclude any parcel with a residential land-use code
   (MassGIS DOR 101–109, 111–125, 013, 031, 970 housing authority; NYS RPS 2xx, 411,
   481–483) **and** a building
   footprint ≥40 m² covering it, unless the parcel is coded vacant. This applies to
   publicly owned parcels too: housing-authority stock is housing.
2. **Not flagged by the improvement-ratio clause alone.** A low building/total value ratio
   (<0.25) makes a parcel a *candidate for review*, never acquirable on its own — in a
   disinvested neighbourhood low values describe occupied homes.
3. **Public ownership established by whole-word owner match**, with decedent estates
   ("ESTATE OF …") and companies (LLC/INC/CORP) excluded before matching.
4. **Unbuilt.** No building ≥40 m² with ≥50% of its footprint on the parcel. Public
   ownership makes *land* a candidate, not a school, hospital or fire station in use.
   *(Added at M1; confirmed by Gary 2026-09-28.)*
5. **Not already a park or protected open space.** Exclude parcels ≥50% covered by an
   existing (baseline) park, coded as protected open space (MassGIS 932; NYS RPS 590,
   96x, 97x), or owned by a parks department. Converting a park into a park adds no
   greenspace. *(Added at M1; confirmed by Gary 2026-09-28.)*

If building or park data is unavailable, 4 and 5 are unknown and the parcel is treated
as not acquirable (fail closed).

The first full `hcd describe` run (Springfield, 2026-09-28) before exclusions 4–5 and the
970 code: 228 "acquirable" parcels / 64.5 ha, of which 37.1 ha (9 parcels, mostly Van
Horn Park conservation land) were existing parks and a 3.8 ha Springfield Housing
Authority parcel passed as land.

Spike 001 measured the effect: 3.3% (Springfield) / 2.5% (Syracuse) of the naive
"acquirable" set was occupied housing; 9/73 and 10/194 "public" flags were private owners.

Recommending acquisition of occupied homes in a low-income neighbourhood is the harm
R7 describes; these are exclusions, not weights.

## Open: displacement risk as a seventh criterion

Whether **displacement risk** (R7, green gentrification) is promoted to a seventh
criterion or surfaced as an output flag. Spike 001 answered the feasibility half:
block-group **renter share is retrievable at 100% coverage** in both pilot areas
(median 66% Springfield, 70% Syracuse). Recent appreciation was not tested. Leaning:
promote it — the occupancy exclusion above shows the tool can cause the harm it is meant
to guard against unless displacement is scored, not just flagged.

Report the two dimensions separately. "High need, hard to build" and "low need, easy to
build" are different findings and collapsing them into one score hides that.
