# 0017 · Windows support for testers: one setup run inside QGIS

**Status:** accepted · **Date:** 2026-12-03 · **Amends:** 0005, 0006, 0016 ("macOS-only is
fine for now")
**Source:** meeting with Prof. Xun, early December 2026: he tests on Windows and could
not follow the macOS-only setup guide.


> **Update (0.4.2, decision [0018](0018-one-zip-first-run-setup.md)):** testers now install
> one ZIP and the plugin's own setup window installs packages; `scripts/install_hcd.py`
> below became `scripts/link_plugin.py` (developers only). Everything else here stands.

## Context
v0.4.0 was verified only on Gary's Mac (QGIS 3.44.14, Apple Silicon). Reading the code
for Windows turned up three problems beyond the guide:
- **Design with AI could never load on Windows.** `hcd_qgis/__init__.py` added the
  side-loaded package folders (`hcd-deps`, `hcd-override`, decision 0005) to `sys.path`
  only on macOS; elsewhere it needed an undocumented `HCD_QGIS_DEPS_BASE` variable. So
  even a correct install of `anthropic` would not be found.
- **Saving scripts failed on Windows.** Generated QGIS scripts contain `→` and `▸`.
  `open(path, "w")` without an encoding uses the Windows code page (cp1252, or cp936 on
  a Chinese-language Windows), which cannot encode them: *Save as…* and *Save design…*
  raised `UnicodeEncodeError`. Reading the zoning-code JSON had the same problem.
- **Setup was bash and Apple-Silicon-only** (`setup_mac.sh`, `install_qgis_deps.sh`,
  `link_qgis_plugin.sh` refuse to run elsewhere), and the plugin was installed by symlink,
  which needs administrator rights or Developer Mode on Windows.

## Decision
| | |
|---|---|
| Platforms | Windows 10/11 x64 and macOS Apple Silicon, QGIS 3.44 LTR official installers (OSGeo4W `.msi` / DMG). Not yet: Intel Macs, Windows on ARM. |
| Package folders | `hcd-deps` / `hcd-override` under QGIS's per-user folder: `~/Library/Application Support/QGIS` (macOS, unchanged), `%APPDATA%\QGIS` (Windows), `$XDG_DATA_HOME/QGIS` (Linux). One function, `hcd_qgis/_paths.py`; the two scripts that run without the plugin keep a copy, and a test checks they agree. |
| Setup | `scripts/install_hcd.py`, run from QGIS's Python console (Show Editor ▸ Open Script ▸ Run). Same steps on both systems, no terminal. It uses QGIS's own Python and pip when present (exact wheel match); otherwise another Python 3 with pip's cross-install flags (the 0005 macOS recipe). `setup_mac.sh` stays as a Mac alternative. |
| Packages installed | `anthropic` only — v0.4 imports nothing else that QGIS lacks (pandana and pulp are not imported). The pydantic pair from 0005 goes to `hcd-override` only if the bundled pydantic fails to import. |
| Plugin install | A link from the QGIS profile to `packages/hcd-qgis/hcd_qgis`: a **directory junction** on Windows (no admin rights; `os.path.realpath` resolves it, so the plugin still finds `hcd-core` in the same checkout), a symlink on macOS. An existing real folder is renamed, never deleted. The installer also turns the plugin on. |
| Text files | Every text read and write passes `encoding="utf-8"`. Scripts that QGIS itself runs (`install_hcd.py`, `qgis_env_check.py`) are ASCII-only, because QGIS's console may read them with the code page; a test enforces it. |
| CI | `hcd-core` tests also run on `windows-latest` with Python 3.12 and QGIS 3.44's pinned library versions, without `PYTHONUTF8`, so a missing encoding fails CI. |
| Env check | Cross-platform; reports required vs optional modules (optional: duckdb, pandana, pulp), so a tester sees a clear pass/fail. |

## Consequences
- The tester guide has one setup chapter with short Windows and Mac parts (QGIS
  download, code folder); everything after the plugin opens is identical.
- Every QGIS point release is still a dependency change (0005): re-run the env check on
  both systems and keep the evidence in `docs/decisions/evidence/`.
- CI tests hcd-core against both bundles: macOS (`constraints-qgis-3.44.txt`) and
  Windows (`constraints-qgis-3.44-windows.txt`).
- Tester checklist gains a first question: does QGIS itself start? Smart App Control
  or an IT code-integrity policy stops it before HCD is involved.
- Still to verify on Windows hardware: the full 5-minute test, *Run in QGIS*, Save
  design (GeoPackage locking), and the Claude API from a university network.

## Verified
- Offline: hcd-core and hcd-cli tests plus the new path tests pass on Linux (155).
- `install_hcd.py` end to end against a stand-in QGIS module on Linux: pip install of
  `anthropic` into `hcd-deps`, plugin link, plugin setting, env check.
- **Windows 11 x64, QGIS 3.44.16 (OSGeo4W `.msi`), 2026-12-03, Gary's laptop.**
  `install_hcd.py` run from the console editor (*Open Script ▸ Run*): found QGIS's own
  Python 3.12 and pip (`apps\Python312\python.exe`), installed anthropic 2.17.0 into
  `%APPDATA%\QGIS\hcd-deps`, linked the plugin with a junction, turned it on, found the
  sample data. QGIS's editor runs the file with `read_text()` (system code page), so
  the ASCII rule is needed. Bundled on Windows: numpy 2.5.4, pandas 3.1.0, shapely
  2.2.0, pyproj 3.8.0, GDAL 3.13.3, geopandas 1.2.0, requests 2.34.2, duckdb 2.0.0,
  networkx 3.7 — newer than the macOS bundle, so CI's Windows job uses
  `constraints-qgis-3.44-windows.txt`. pydantic imported without an override.
- **The 5-minute test, live on the same laptop** (real Claude API, after Smart App
  Control was off): plugin opens from *Plugins*, Syracuse loads, Near Westside → Search
  → 9 zones / 2.4 ha; Claude proposed A1 Fitch St Park (0.209 ha) → *Script* → *Run in
  QGIS* ✓ 0.0 m² apart → *Save as…* wrote `hcd_A1.py` + inputs; "Keep A1 5 m back from
  Fitch St" → A2 0.202 ha → Apply → *Save design…* (writes `_qgis.py`, failed before
  the UTF-8 fix) → Undo; "what would a 5 m road setback change?" → Apply 9 → 6 zones →
  Undo 6 → 9. Same numbers as the macOS run in 0016. First import of the package stack
  in a new QGIS session took ≈30 s (Defender scanning); later ones are instant.
- **Smart App Control blocks QGIS.** First `qgis_app.dll`, then pyogrio's `_ogr` DLL
  (Code Integrity events 3033/3077, policy `{0283ac0f-…}`, Smart App Control's
  built-in policy). It kept enforcing (`VerifiedAndReputablePolicyState = 1`) after the
  Windows Security page showed Off. HCD cannot run with it on, and it has no per-app
  exception. The setup script now names the block; the README explains the fix.
- **Running setup twice in one QGIS session failed on Windows**: QGIS had the
  anthropic stack's compiled files open, so `pip --upgrade --target` could not replace
  them. Setup now keeps an existing install, and says to restart QGIS if pip still
  meets locked files.
