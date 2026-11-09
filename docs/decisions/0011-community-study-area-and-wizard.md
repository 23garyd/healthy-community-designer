# 0011 · Community-scale study area, and a step-by-step dock

**Status:** accepted · **Date:** 2026-11-04 · **Amends:** 0009 (study area = whole city)

## Context
Review with Prof. Xun (early November 2026):
- shrink the study area to a community: a smaller jurisdiction of several census tracts;
  pick a smaller area of Syracuse and do something more detailed there;
- the dock should not show every step at once. Beginners need step-by-step pages, like
  a wizard, with Next and Back. The layout will change again later.

## Decision
1. **A community is a `StudyArea` cut from a loaded city.** `StudyArea` gains
   `boundary_geom` (a boundary given directly, WGS84) and `parent` (the city's key).
   Every engine function that takes a study area works on a community unchanged. Existing
   cache fingerprints are unchanged (tested).
2. **Two ways to define one** (`hcd_core.models.community`):
   - **census tracts**, dissolved from the city package's block groups, so no download is
     needed and block groups always nest. Tracts with < 50 % of their area inside the
     city limits are not offered;
   - **any polygon**, from the selected features of a layer (a neighbourhood outline).
   Both are clipped to the city limits.
3. **Preset: Near Westside = tracts 30, 39 and 40.** Statistical Atlas places tracts 30
   and 39 in the Near Westside; tract 40 lies between them and is not assigned to a single
   neighbourhood. Without it the community is two separate pieces. The three tracts hold
   about 6,600 residents (ACS 2024; Statistical Atlas estimates ≈ 6,950 for the
   neighbourhood). Neighbourhood lines don't follow tracts, so the preset can be edited.
4. **No re-download: a community is a subset of the city layers**
   (`hcd_core.data.subset.subset_layers`), with the margins the providers already use:
   parks 800 m beyond the line (edge residents are credited with parks just across it;
   `in_study_area` recomputed), buildings 50 m (setbacks at the edge), parcels and block
   groups that touch the community. Zones are clipped to the community line by the engine.
5. **Suitability keeps its whole-city meaning.** Scores are normalised over the whole
   surface first, then cropped to the community (`within=`). A "0.7" in the Near Westside
   means the same as a "0.7" anywhere else in Syracuse.
6. **The dock is a wizard** (`hcd_qgis.wizard.Wizard`): one page per step, a step bar,
   Back / Next. Next is disabled until the page is complete, and the reason is shown under
   the page. It is a widget inside the dock, not a modal `QWizard`, because the map must
   stay live (picking tracts, threshold preview, editing). The page list is the `PAGES`
   table in `dock.py`. Each page has a builder, a readiness check, an optional commit
   (`on_next`) and an optional refresh (`on_enter`), so pages can be reordered or regrouped
   without touching the logic.

   | # | Page | Next is allowed when |
   |---|---|---|
   | 1 | Choose a city | a supported city with a study package is selected (Next loads it) |
   | 2 | Study area | whole city, or ≥ 1 tract ticked, or a boundary layer used (Next cuts the layers) |
   | 3 | Data sources and accuracy | always |
   | 4 | Suitability | a suitability layer is chosen |
   | 5 | Eligible land | ≥ 1 zoning district ticked |
   | 6 | Zone rules and target | always |
   | 7 | Search | the search for this study area has finished (opens page 8 automatically) |
   | 8 | Results, edits and export | — |

## Measured (Syracuse sample, threshold 0.30, min zone 0.2 ha; container run)
| | Whole city | Near Westside (30 + 39 + 40) |
|---|---|---|
| Area / residents | 66.4 km² / 146,240 | 2.2 km² / ≈ 6,600 |
| Parcels searched | 41,576 | ≈ 1,900 |
| Proposed zones / area | 75 / 51.0 ha | 10 / 2.8 ha |
| Search time | 29 s | 1.6 s |

## Consequences
- Proposed Near Westside zones are mostly 0.2 to 0.5 ha. Access figures count only parks
  of at least 0.5 ha (0007), so these zones add park area but show **+0 residents within
  400 m**. The minimum-zone-size question in SOW v0.2 §6 now matters at community scale.
- The data-quality checks are still measured for the whole city; the Data page says so.
- Not done yet: the settings are still read from the widgets. A separate settings object
  would make the next layout change cheaper.
