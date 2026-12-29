# hcd-qgis

QGIS plugin: the **Healthy Community Designer** dock. A thin adapter over `hcd-core`:
widgets, layer loading/styling, a background `QgsTask`, and the edit → re-validate loop.
All geometry logic lives in `hcd_core.engine.zoning` (decision 0009).

GPL-2.0-or-later, because it imports PyQGIS ([decision 0003](../../docs/decisions/0003-license-split.md)).

## Install

Testers: `hcd_qgis-<version>.zip` from the release → *Plugins ▸ Manage and Install
Plugins ▸ Install from ZIP* on any OS. The ZIP carries `hcd_core` (`_core/`) and the
Syracuse sample (`data/samples/`); `scripts/build_plugin_zip.py` builds it.

Dev (macOS): `bash scripts/link_qgis_plugin.sh` symlinks `hcd_qgis` into the QGIS profile;
restart QGIS → Plugins ▸ Manage ▸ Installed → tick **Healthy Community Designer**. Use
*Plugin Reloader* for the edit loop. In a checkout `__init__.py` prepends
`packages/hcd-core/src` (via the symlink's real path) instead of `_core/`.

**Python packages** ([decision 0018](../../docs/decisions/0018-one-zip-first-run-setup.md)):
opening the panel runs `deps.check()`; if anything the core needs is missing, broken or
the wrong version, `setup_dialog.SetupDialog` explains it and installs it with pip into
`<QGIS user folder>/hcd/py3.X/{override,deps}` — override prepended to `sys.path`, deps
appended. The 0.4.0 macOS folders `hcd-override` / `hcd-deps` are still read.

## Workflow in the dock

The dock is a step-by-step wizard ([decision 0011](../../docs/decisions/0011-community-study-area-and-wizard.md)):
one page per step, a numbered step bar, **Back** and **Next**. Next stays disabled until
the page is complete, and the reason is shown just above it.

1. **Choose a city.** Next loads its study package (`study_area`, `zoning_districts`,
   `parcels` with `zoning`, `buildings`, `parks`, `demographics`).
2. **Study area.** The whole city, or **a community**: census tracts ticked in the list or
   clicked on the map (*Pick on map*), a preset such as *Near Westside* (tracts 30, 39,
   40), or the selected features of any polygon layer. Next cuts the city's layers down
   to the community; no download.
3. **Data sources and accuracy.** Where every layer comes from and how it was checked.
4. **Suitability.** Any raster (band 1) or polygon layer with a numeric score; the
   threshold slider previews what counts as suitable.
5. **Eligible land.** ReZone districts, acquirable only, publicly owned only, exclude
   existing parks.
6. **Zone rules and target.** The validation gate (size, width, building setback, road
   setback from the right-of-way, smoothing, compactness) and
   the target: every valid zone, +N ha, or +N % park area.
7. **Search.** A summary of every choice, then *Search*. A community searches on the
   GUI thread in about a second (0016); the whole city runs as a background task. Results
   open when it finishes.
8. **Results, edits and export.** Summary (including average park area within 400 m of
   home, before → after, [0012](../../docs/decisions/0012-access-park-area-within-reach.md)),
   zone table, click-a-zone popup. *Edit zones* → reshape or draw → *Re-validate edits* →
   *Export…* (`.gpkg` + `.json` with the full settings; *Reuse settings from an export…*
   on the Search step loads them back).
9. **Design with AI** ([0014](../../docs/decisions/0014-ai-design-assistant.md)). Chat with
   Claude about the study area and the search results: "increase park area by 10%",
   "expand Skiddy Park by 20 m", "merge the small zones on Gifford St". Claude reads the
   map through tools and **proposes** edits, which are built by fixed rules and checked by
   the same gate as the search. Its questions appear as clickable answers; a plan arrives
   ticked in the *Proposals* checklist. Proposals wait for **Apply** (shape edits do not, see 0020);
   proposals that fail the gate cannot be applied. **Undo** puts an applied proposal back
   to pending (applied search settings: the search re-runs with the earlier settings).
   The box under the list explains the selected proposal. Pending proposals are drawn in the
   **HCD proposals** layer, applied ones in **HCD design**. Starting a new search starts a
   new conversation.

   Since [0015](../../docs/decisions/0015-qgis-scripts-revisions-settings.md):
   - **Script…** (or double-click a row) shows a proposal as a QGIS Processing script:
     a *Steps* tab in plain words and a *Python script* tab, checked against HCD's polygon.
     **Run in QGIS** adds the result to the group *HCD scripts* and says whether it
     matches; **Save as…** writes the script with a copy of its inputs, so it runs alone
     ([0016](../../docs/decisions/0016-tester-release.md)).
   - Claude can **revise** a park expansion to another distance ("only 10 m"); the revision
     replaces it when applied, and rejecting the revision brings the original back.
   - Claude can **try other search settings** ("what would a 5 m road setback change?"):
     a settings proposal shows zones before vs after; applying it re-runs the search
     without leaving the page, and the conversation continues.
   - *Save design…* writes the GeoPackage, `_qgis.py` + `_inputs.gpkg` (rebuild the design
     in QGIS), `_replay.py` and the session log.

   **API key:** `ANTHROPIC_API_KEY` (Settings ▸ Options ▸ System ▸ Environment), or paste it
   on the page once: it is stored in QGIS's encrypted authentication database (QGIS asks
   for its master password), never in settings or the project. Requests go to Anthropic's
   API and include summaries of the study area, including parcel addresses and owners.
   The same session also works from the Python console: `from hcd_qgis.agent_console
   import start; hcd = start()`.

**Where the panel sits** ([0019](../../docs/decisions/0019-tabbed-panel-and-questions-on-every-step.md)):
a tab in QGIS's left column beside Layers and Browser (`placement.py`); switch with the tabs
at the bottom, or press the toolbar button to bring it to the front.

**Reshaping** ([0020](../../docs/decisions/0020-edit-geometry.md)): on step 9 tell Claude what to
change ("split Z04 in two"). It is done at once, concerns are named, Undo takes it back. The
same request typed under *Ask Claude* on step 8 is carried out on step 9.

**Ask Claude** (steps 1–8, `ask_panel.py`): click an offered question or type one. The answer
uses that page's current settings and results (`step_state.py`) and changes nothing. After
changing `GUIDE` or `ASK_PROMPT` in `hcd_core/agent/ask.py`, re-run
`scripts/run_ask_evals.py`.

Every choice on every page is one `DockSettings` object (`settings.py`); the search,
the summary and the export read only from it.

The steps are the `PAGES` table at the top of `dock.py`; `wizard.py` holds the generic
Back/Next container.

## Tests

`tests/test_dock_smoke.py` drives every page headlessly on the real Syracuse package
(skipped without PyQGIS or without `data/samples/syracuse_city.gpkg`).
`tests/test_placement.py` tests the tab logic. `tests/test_ask_panel.py`,
`tests/test_assistant_panel.py` and `tests/test_agent_console.py` test the AI pages and
session with a scripted stand-in for Claude, so they need no key or network
(`HCD_LIVE=1` plus a key adds one live call):

```bash
QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q
HCD_SHOTS=/tmp/hcd_shots ...   # also saves a PNG of every page
```

Qt5/Qt6 rules ([0006](../../docs/decisions/0006-platform-targets.md)): `qgis.PyQt` only,
fully scoped enums, `QAction` import shim.
