# 0018 · One ZIP for every OS; the plugin installs its own Python packages

**Status:** accepted · **Date:** 2026-12-04 · **Extends:** 0005, 0016
**Source:** Prof. Xun is testing on Windows (QGIS 3.44.16, standalone installer, admin
rights). The 0.4.0 install — clone the repo, download the sample ZIP, run
`scripts/setup_mac.sh` in Terminal — is macOS-only, and asking each tester to run a
diagnostic script before they can start doesn't scale to more testers.

## Decision
1. **One file to install.** `scripts/build_plugin_zip.py` builds `hcd_qgis-<version>.zip`:
   the plugin, `hcd_core` vendored as `hcd_qgis/_core/hcd_core` (Apache-2.0 licence
   alongside; the plugin stays GPL — 0003), and the Syracuse study package in
   `hcd_qgis/data/samples/` (≈20 MB). Testers use *Install from ZIP* on any OS. A
   `release.yml` workflow attaches it to every published GitHub release.
2. **The plugin sets itself up.** Opening the panel first runs `deps.check()` — an import
   of each package `hcd-core` needs, in QGIS's own Python, with the minimum versions from
   `packages/hcd-core/pyproject.toml` (a test keeps the two in step). If anything is
   missing, broken or the wrong version, a setup window says so in plain words and
   **Install** fixes it with pip. Nothing is installed outside QGIS's user folder.
3. **Where packages go** (per Python version, so a QGIS 4 / Python 3.13 upgrade starts
   clean): `<QGIS user folder>/hcd/py3.X/`
   - `deps` — packages QGIS lacks; **appended** to `sys.path`, so QGIS's copies win;
   - `override` — packages QGIS bundles broken or too old (macOS 3.44.14's pydantic);
     **prepended**. pip is pinned (constraints) to the versions QGIS already loads, and
     anything it adds that QGIS already has at the same version is pruned, so the
     override folder holds only the fix. A replaced package's exact pins move with it
     (pydantic → pydantic-core).
   The 0.4.0 macOS folders (`hcd-override`, `hcd-deps`) are still read, so existing
   setups keep working without reinstalling.
4. **How pip runs**, first that works: QGIS's own interpreter as a child process
   (Windows `apps\Python3xx\python.exe`; Linux system Python) → pip inside QGIS on a
   worker thread → any other Python 3 cross-installing wheels for QGIS's Python and
   platform tags. Wheels only (`--only-binary=:all:`); QGIS's proxy setting is passed on.
5. **Only what the code imports.** pandana and pulp are dropped from the install (nothing
   imports them; 0005's macOS 15 floor for pandana goes with them). `anthropic` is
   optional: the map tools open without it and the window offers *Not now*.
6. **Diagnostics without scripts.** *Plugins ▸ Healthy Community Designer ▸ Set up Python
   packages…* reopens the window; **Copy report** copies QGIS/Python versions, paths,
   each package's state and the pip log tail. It replaces asking testers to run
   `scripts/qgis_env_check.py`.

## Verified (QGIS 3.34.4, Python 3.12, Ubuntu 24.04, offscreen)
That QGIS lacks pandas, shapely, pyogrio, geopandas, networkx, pydantic and anthropic, and
bundles numpy 1.26.4 / pyproj 3.6.1 — a good stand-in for "a QGIS without the stack".
Installed from the ZIP into an empty profile:
- **Each pip route** — QGIS's interpreter (9 s), pip inside QGIS (8 s), Python 3.13
  cross-installing for 3.12 (6 s): all seven installed, QGIS's numpy and pyproj kept,
  the panel then loaded the Syracuse package and all 9 map layers with every feature.
- **Broken bundled pydantic** (2.13.4 + pydantic-core 2.48.0, the exact macOS 3.44.14
  pair): flagged *cannot be loaded*, fixed in `override` (pydantic 2.14.4 + core 2.50.5
  only), asked for a restart; in a fresh process every package checked OK.
- **Offline**: the window says pypi.org can't be reached and to check the proxy; *Try
  again* stays available.
- `tests/test_deps.py` (15 tests, no QGIS needed, in CI) and the existing headless plugin
  suite (51 tests) pass.

## Consequences / open
- **Windows is unverified** until a first real run: the interpreter path, wheel
  availability on Windows-on-ARM, and security software blocking pip are the risks. The
  window's report is the feedback channel.
- On Linux, when pip has to add pyogrio (it carries its own GDAL), GDAL prints harmless
  `sqlite … unable to open database file` warnings while QGIS opens the same GeoPackage;
  layers load fully. Not expected on macOS/Windows, where QGIS bundles pyogrio or locks
  files differently.
- The macOS 0.4.0 Terminal setup (`setup_mac.sh`, `install_qgis_deps.sh`) is kept for
  developers, no longer for testers. The Word user guide's install chapter is outdated
  (noted in `docs/user-guide/README.md`) until its next revision.
- If the plugin is ever published on plugins.qgis.org, the bundled sample data must move
  to a download (size limit) and the core may move to a pip-installed package.
