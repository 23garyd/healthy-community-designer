# 0017 · Windows support for testers: one setup run inside QGIS

**Status:** accepted · **Date:** 2026-12-03 · **Amends:** 0005, 0006, 0016 ("macOS-only is
fine for now")
**Source:** meeting with Prof. Xun, early December 2026: he tests on Windows and could
not follow the macOS-only setup guide.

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
- `constraints-qgis-3.44.txt` holds the macOS bundle's versions; if Windows bundles
  different ones, CI should test both sets.
- Still to verify on Windows hardware: the full 5-minute test, *Run in QGIS*, Save
  design (GeoPackage locking), and the Claude API from a university network.

## Verified
- Offline: hcd-core and hcd-cli tests plus the new path tests pass on Linux (155).
- `install_hcd.py` end to end against a stand-in QGIS module on Linux: pip install of
  `anthropic` into `hcd-deps`, plugin link, plugin setting, env check.
- Windows (QGIS 3.44.16, OSGeo4W `.msi`): *pending — see `evidence/0017-*`.*
