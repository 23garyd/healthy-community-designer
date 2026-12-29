# 0018 · One ZIP for every OS; the plugin installs its own Python packages

**Status:** accepted · **Date:** 2026-12-04 · **Extends:** 0005, 0016, 0017 · **Version:** 0.4.2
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

## Merged with 0017 (Windows support)
Written in a parallel session as "0017 / 0.4.1"; rebuilt on top of 0017's branch and
renumbered. From 0017 it keeps: UTF-8 for every text file, CI against Windows QGIS's
bundled versions, and the 0.4.1 Windows folder `%APPDATA%\QGIS\hcd-deps` (still read,
like the macOS one). 0017's `scripts/install_hcd.py` became `scripts/link_plugin.py`,
for developers only. Added from the 0.4.1 Windows run:
- a DLL that **Smart App Control** or an IT code-integrity policy blocks ("An
  Application Control policy has blocked this file") is shown as *Windows blocked it*,
  with the fix, and is **not** queued for pip — a reinstalled copy is blocked the same way;
- pip failing because QGIS has the files open (WinError 5/32) says to restart QGIS and
  install before opening the panel;
- a wait cursor while the first check imports the stack (≈30 s on Windows the first time).

## Verified on Windows (2026-12-03, Gary's laptop: Windows 11 x64, QGIS 3.44.16 .msi)
From a clean state (0.4.1 link and `hcd-deps` set aside): *Install from ZIP* →
`hcd_qgis-0.4.2.zip` installed and enabled; *Set up Python packages…* in the menu.
Opening the panel showed the setup window: everything bundled ✓ (gdal 3.13.3, numpy 2.5.4,
pandas 3.1.0, shapely 2.2.0, pyproj 3.8.0, pyogrio 0.13.0, geopandas 1.2.0, requests
2.34.2, networkx 3.7, **pydantic 2.14.2 — not broken on Windows**), only anthropic missing.
**Install** used QGIS's own Python (`apps\Python312\python.exe`) and finished in ≈2 min
(most of it Windows Defender scanning the new files) → "Everything … is installed" →
*Open the panel*. Then, with the sample data from inside the plugin: Near Westside →
Search → 9 zones / 2.4 ha; Claude → A1 Fitch St Park 0.209 ha → *Run in QGIS* ✓ 0.0 m²
apart → Apply → *Save design…* ✓. (Revisions and settings previews use code this change
does not touch; they passed on the same laptop under 0017.) The API key saved under 0.4.1
was found in QGIS's auth database with no prompt.

## Consequences / open
- Windows on ARM and Intel Macs are untested; the window's **Copy report** is the
  feedback channel.
- On Linux, when pip has to add pyogrio (it carries its own GDAL), GDAL prints harmless
  `sqlite … unable to open database file` warnings while QGIS opens the same GeoPackage;
  layers load fully. Not expected on macOS/Windows, where QGIS bundles pyogrio or locks
  files differently.
- The macOS 0.4.0 Terminal setup (`setup_mac.sh`, `install_qgis_deps.sh`) is kept for
  developers, no longer for testers. The Word user guide (0.4.2) describes the ZIP install.
- Smart App Control still has to be **Off** on Windows for QGIS itself to start; nothing
  in the plugin can change that (0017).
- If the plugin is ever published on plugins.qgis.org, the bundled sample data must move
  to a download (size limit) and the core may move to a pip-installed package.

## Update (0.5.0): updates through the Plugin Manager
Each release also carries `plugins.xml`, the list QGIS's Plugin Manager reads. Testers add
`…/releases/latest/download/plugins.xml` once under *Settings ▸ Plugin Repositories*; QGIS
then offers each new version under *Upgradeable*. The release must not be a draft or a
pre-release ("latest" skips both), and its tag must equal the version in `metadata.txt`.
Checked in QGIS 3.44.14 on Linux, 0.4.2 → 0.5.0; not yet on Windows or macOS. On Windows,
update before opening the panel, because an open sample layer locks its file.
