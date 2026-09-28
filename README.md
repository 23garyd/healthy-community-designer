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

## Current state — M0 (foundations)

Code side of M0 is done; the remaining M0 exit items are non-code (SOW §10 Q8–Q12:
licence split, IP, roles, disclosure; integration contract with Chris).

| Decision | Outcome |
|---|---|
| [0004](docs/decisions/0004-pilot-selection.md) | R1 retired for states with a statewide parcel aggregator. (Pilot choice superseded by 0008.) |
| [0005](docs/decisions/0005-qgis-python-deps.md) | QGIS 3.44 bundles the whole M1 stack; pandana/pulp/anthropic side-loaded. |
| [0006](docs/decisions/0006-platform-targets.md) | QGIS 3.44 LTR (primary) + 4.2 LTR (forward); Python 3.12. |
| [0007](docs/decisions/0007-min-park-size.md) | Minimum park size 0.5 ha for access and for candidate sites. |
| [0008](docs/decisions/0008-pilot-reselection.md) | **Pilot: Syracuse, NY — Near Westside.** Springfield is the M6 validation site. |

## M1 — data & core skeleton (code complete)

`hcd-core` now has the data layer (`DataProvider`, on-disk versioned cache, provenance,
ArcGIS pagination, Overpass mirror rotation), providers for parcels (MassGIS / NYS, with
the criterion 4 exclusions), Overture buildings, OSM pedestrian network, parks (OSM +
ParkServe cross-check) and ACS/TIGER demographics, plus `describe_community`.
`hcd describe "Syracuse, NY"` is the M1 exit command — see
[`packages/hcd-cli`](packages/hcd-cli/README.md). Work queue:
[`docs/backlog.md`](docs/backlog.md).

## Setup

```bash
# 1. environment
conda env create -f environment.yml && conda activate hcd
#    (or: python -m venv .venv && source .venv/bin/activate && pip install -r requirements-spike.txt)

# 2. secrets — never committed
cp .env.example .env    # then fill in CENSUS_API_KEY
set -a; source .env; set +a

# 3. core package + checks (what CI runs)
pip install -e "packages/hcd-core[dev]" -e packages/hcd-cli
pytest packages/hcd-core/tests packages/hcd-cli/tests -q && ruff check packages/

# 4. M1 exit: profile the pilot (needs network; cached under ~/.cache/hcd)
hcd describe "Syracuse, NY" --json out/syracuse.json --gpkg out/syracuse.gpkg
```

### QGIS (plugin work, M3+)

Install **QGIS 3.44 LTR from the official installer** at qgis.org — not Homebrew, not
older "PR" builds (decision 0006). Then, on macOS / Apple Silicon:

```bash
bash scripts/install_qgis_deps.sh        # side-loads pandana, pulp, anthropic (decision 0005)
# restart QGIS, then in its Python console:
exec(open('scripts/qgis_env_check.py').read())   # use the absolute path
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
