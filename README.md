# Healthy Community Designer

An AI planning assistant, embedded in QGIS, that helps under-resourced communities
design healthier built environments using open data and open-source tools.

See the [SOW & System Architecture](docs/architecture.md) for the full design.

---

> ### ⚠️ Pre-publication status — read before pushing this anywhere public
>
> Per SOW §5.3 and risk R10, **the licence structure and IP ownership are not yet
> settled**. Until the university technology transfer office has been consulted and
> the professor has signed off on the open-core split:
>
> - this repository stays **private**;
> - the licence files in this tree are the *proposed* structure, not a granted licence;
> - no external contributors are added (a licence is very hard to change once they are).
>
> Tracking items: SOW §10 Q8–Q12.

---

## Repository layout

```
packages/
  hcd-core/     W1 — headless Python library. No QGIS import, ever. Apache-2.0.
  hcd-qgis/     W2 — QGIS plugin. Thin adapter over hcd-core. GPL-2.0-or-later.
  hcd-cli/      Headless batch runs and testing.
knowledge/      W4 — curated corpus + citation manifest. Separately licensed.
docs/           Architecture, criteria spec (D3), decision records.
spikes/         Time-boxed throwaway experiments. Deleted once they answer their question.
validation/     D8 — retrospective backtest.
data/samples/   Small fixtures only. Real data is cached, never committed.
```

### The one structural rule

`hcd-core` must remain installable and testable with `pip install hcd-core` and **no
QGIS present**. If a PyQGIS import leaks into the core we have traded ArcGIS lock-in for
QGIS lock-in and will face the same rewrite again when a web version is needed
(SOW §5.1). This is enforced in CI by `packages/hcd-core/tests/test_no_qgis_import.py`
— that test failing is not a nuisance, it is the guardrail doing its job.

## Current state

Nothing is built yet. The only live work is:

- **[`spikes/001-parcel-feasibility/`](spikes/001-parcel-feasibility/)** — answers whether
  parcels, buildings, roads, parks, and block-group demographics can actually be
  assembled for a real candidate community. This is the test of **R1**, the highest-risk
  assumption in the Tier 2 design. Run this before writing a line of `hcd-core`.

## Setup

```bash
# 1. environment
conda env create -f environment.yml && conda activate hcd
#    (or: python -m venv .venv && source .venv/bin/activate && pip install -r requirements-spike.txt)

# 2. secrets — never committed
cp .env.example .env    # then fill in CENSUS_API_KEY
set -a; source .env; set +a

# 3. run the spike
jupyter lab spikes/001-parcel-feasibility/parcel_feasibility_spike.ipynb
```

## Secrets

Environment variables only. There is no committed config file with keys in it, and
there will not be one (SOW Appendix C, item 3). `.env` is gitignored and CI greps the
diff for key-shaped strings. Two carried-forward actions from previous project
archives: **revoke and regenerate the exposed Gemini and Census API keys** before this
repo goes anywhere.

## Licence (proposed, not yet granted — see banner above)

| Component | Proposed licence |
|---|---|
| `packages/hcd-core` | Apache-2.0 |
| `packages/hcd-qgis` | GPL-2.0-or-later (required by the PyQGIS dependency) |
| `knowledge/` | Separate; curation is the proprietary asset |
