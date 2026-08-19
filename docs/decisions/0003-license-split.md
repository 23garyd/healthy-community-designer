# 0003 · Open-core licence split

**Status:** PROPOSED — not yet approved · **Date:** 2026-08 · **Source:** SOW §5.3, R10

## Context
QGIS is GPL v2. A plugin importing PyQGIS is generally a derivative work and must be
GPL-compatible, so a closed-source paid QGIS plugin is not a viable business model.

## Proposal
| Component | Licence |
|---|---|
| `hcd-core` | Apache-2.0 |
| `hcd-qgis` | GPL-2.0-or-later |
| `knowledge/` | Separate; curation is the proprietary asset |
| hosted service | Proprietary |

Revenue from curated/licensed data access, hosted compute and managed knowledge bases,
per-deployment onboarding with local policy ingestion, grant-application support, and a
commercial tier for consultancies.

## Blocked on
- SOW §10 Q8 — professor sign-off on the split.
- SOW §10 Q10 — RoundaboutDesigner IP status with the university technology transfer
  office. It originated as coursework; the university may have a claim.
- SOW §10 Q11–Q12 — contractor vs co-founder terms; conflict-of-interest disclosure.

**Until this is accepted the repository stays private.** A licence is very hard to
reverse once external contributors appear.
