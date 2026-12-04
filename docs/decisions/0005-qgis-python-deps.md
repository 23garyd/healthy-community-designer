# 0005 · QGIS embedded Python can carry the HCD stack — with a pinned side-load

**Status:** accepted for QGIS 3.44 (macOS) · 4.2 pending · **Date:** 2026-09-28 ·
**Extended by** [0017](0017-windows-support.md) (Windows) and [0018](0018-one-zip-first-run-setup.md): the plugin now installs the side-load itself, on any OS.
**Source:** SOW M0 risk "scientific stack inside QGIS's interpreter"; spike 002
(spike deleted; evidence `docs/decisions/evidence/0005-env_check_3_44_14.json`).
Tooling kept: `scripts/install_qgis_deps.sh` (the recipe below) and
`scripts/qgis_env_check.py` (re-run per QGIS release).

## Context
`hcd-qgis` runs inside QGIS's own Python, not the `hcd` conda env. If geopandas,
GDAL, pandana, pulp or the Anthropic SDK can't import there, the headless-core /
thin-plugin split (0001) needs a subprocess boundary instead of a direct import.

## Findings (QGIS 3.44.14 LTR, official DMG, macOS 15.0, Apple Silicon)
- **Bundled, zero install:** Python 3.12.11, GDAL 3.13.3, PROJ 9.8.1, numpy 2.5.2,
  pandas 3.0.5, shapely 2.1.2, pyproj 3.7.2, pyogrio 0.13.0, geopandas 1.1.4,
  duckdb 1.5.5, networkx 3.6.1, requests, scipy, scikit-learn. **All M1 deps are present.**
- **Not bundled:** pandana, pulp, anthropic. All install as wheels via
  `pip --target` — pandana only with the `macosx_15_0_arm64` tag (0.8 publishes no older
  Apple Silicon wheel, so **pandana on Apple Silicon requires macOS 15+**).
- **QGIS 3.44.14 ships a broken pydantic:** pydantic 2.13.4 bundled alongside
  pydantic-core 2.48.0 (needs 2.46.4). `import pydantic` fails in stock QGIS, which
  takes down anything built on it — anthropic 1.8 and pulp 4.0 both are.
- **The legacy build (3.42.1 "PR" DMG) is unusable:** Python 3.9.5 / GDAL 3.3.2, too
  old for geopandas 1.1 / shapely 2.1. Pin the official LTR DMG in onboarding docs.

## Decision
Keep the direct-import architecture (0001 unchanged). Extra packages are side-loaded
from two folders under `~/Library/Application Support/QGIS/`:

| Folder | sys.path | Contents | Rule |
|---|---|---|---|
| `hcd-override` | **prepended** | pydantic 2.13.5 + pydantic-core 2.46.5 | only packages whose bundled copy is broken; keep minimal |
| `hcd-deps` | appended | pandana, pulp, anthropic (+ their deps) | QGIS's bundled copy always wins |

Install recipe (verified; automated in `scripts/install_qgis_deps.sh`):
```
T="$HOME/Library/Application Support/QGIS"
python3 -m pip install --only-binary=:all: --python-version 3.12 --platform macosx_11_0_arm64 --target "$T/hcd-deps" pulp anthropic
python3 -m pip install --only-binary=:all: --python-version 3.12 --platform macosx_15_0_arm64 --target "$T/hcd-deps" pandana
python3 -m pip install --no-deps --only-binary=:all: --python-version 3.12 --platform macosx_15_0_arm64 --target "$T/hcd-override" pydantic==2.13.5 pydantic-core==2.46.5
```

## Consequences
- M3 needs a first-run dependency installer in `hcd-qgis` that does the above, pinned
  against the bundled versions of the QGIS it's running in — not a README step.
- Treat every QGIS point release as a dependency change: re-run `env_check` in CI or a
  release checklist; the override list can grow or shrink.
- Revisit pandana vs networkx at M2 (macOS 15 floor, heavy PyTables/HDF5 deps).
- Report the pydantic mismatch upstream to the QGIS macOS packaging.
- **Open:** repeat on QGIS 4.2 LTR (Qt6) and Windows/OSGeo4W before M3.
