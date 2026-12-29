# Healthy Community Designer

A QGIS plugin that finds land where a new park would help a neighbourhood most and could
realistically be built, and lets a planner refine the result in plain English with an AI
assistant (Claude). Claude reshapes zones and parks directly, names any rule the new shape
breaks, and every change can be undone; new parks and plans wait for the planner to apply
them. Every shape is drawn by fixed rules and comes with a runnable QGIS script.

**Status: v0.5.0, tester release (December 2026).** Sample city: Syracuse, NY, with the
Near Westside community preset. QGIS 3.44 LTR on Windows 10/11 (64-bit) or macOS; one ZIP,
and the plugin installs the Python packages it needs itself (decisions
[0017](docs/decisions/0017-windows-support.md), [0018](docs/decisions/0018-one-zip-first-run-setup.md)).
The step-by-step **user guide** (Word) is in [`docs/user-guide/`](docs/user-guide/).

> **Source available, licence pending.** The code is public so it can be read and
> evaluated, but no open-source licence has been granted yet: the licence split is still
> being decided (SOW §5.3, risk R10, [decision 0003](docs/decisions/0003-license-split.md)).
> Outside contributions are not accepted until it is.

---

## Quick start (testers)

**You need:** QGIS **3.44 LTR** on a Windows 10/11 PC (64-bit) or a Mac; internet for
the first start; a Claude API key (`sk-ant-…`) for *Design with AI*; about 10 minutes.
No Terminal, and no administrator rights after QGIS is installed.

1. **Install QGIS 3.44 LTR.** <https://qgis.org> → **Download** (you can skip the
   donation) → the **Long Term Release (3.44 LTR)**, not the latest version.
   - **Windows:** *Long Term Version for Windows (3.44 LTR)*, an `.msi`. Run it and accept
     the defaults; Windows asks for permission to install.
   - **Mac:** *Long Term Version for macOS (3.44 LTR)*, a `.dmg`. Drag QGIS to
     Applications. Use this installer, not Homebrew.

   **Open QGIS once to check that it starts.** On Windows, if it says *"Could not load
   qgis_app.dll … An Application Control policy has blocked this file"*, see
   [If something goes wrong](#if-something-goes-wrong).

2. **Download the plugin**: `hcd_qgis-0.5.0.zip` from the repository's **Releases** page
   (or the copy you were sent). Don't unzip it. It includes the Syracuse sample data.

3. **Install it**: *Plugins ▸ Manage and Install Plugins ▸ Install from ZIP* → choose the
   ZIP → **Install Plugin**. (QGIS may warn about installing plugins from untrusted
   sources — this is the one you meant to install.)

4. **Open it**: *Plugins ▸ Healthy Community Designer*. The first time, a setup window
   lists the Python packages this QGIS lacks. Press **Install** (a minute or two). If it
   says so, quit and reopen QGIS. Then open the plugin again. On Windows the first start
   after that can take about 30 seconds while Windows scans the new files.

5. **Add the API key** the first time you ask Claude a question or reach *Design with AI*: paste it in
   the box that appears and press *Save key*. QGIS stores it in its encrypted password
   store (it may ask you to create a QGIS master password; remember it).

*Plugins ▸ Healthy Community Designer ▸ Set up Python packages…* reopens the setup window
at any time; its **Copy report** button copies what it found about your QGIS, to paste
into a bug report.

### Updating
**Once**, right after starting QGIS and before opening the plugin: *Plugins ▸ Manage and
Install Plugins ▸ Settings ▸ Plugin Repositories ▸ Add…*, name **HCD**, URL

```
https://github.com/23garyd/healthy-community-designer/releases/latest/download/plugins.xml
```

Then *Upgradeable* ▸ **Healthy Community Designer** ▸ **Upgrade Plugin**, and restart QGIS.
From then on QGIS says when a new version is out. The API key and Python packages are kept.

### Try it (5 minutes)
1. *Choose a city* → **Syracuse** → Next.
2. *Study area* → **A community** (Near Westside is preselected) → Next.
3. Next through *Data sources*, *Suitability*, *Eligible land* and *Zone rules* (the
   defaults are fine).
4. *Search* → **Search**. About a second later the results open: 9 candidate zones.
5. Next → *Design with AI*. Click the suggestion **"Turn the best candidate zone into a
   park."**
6. **Script (A1)…** → **Run in QGIS**: QGIS redraws the park with its own Processing tools
   and says it matches. Close the dialog.
7. Type **"Pull the Fitch St side in 5 m."** Claude changes the shape right away; the old
   outline stays as a dashed line. Press **Undo this change**.
8. Ask **"What would a 5 m road setback change?"**, then **Apply** the settings proposal
   (the search re-runs) and **Undo** it.

The [user guide](docs/user-guide/) explains every page and button, and has a
troubleshooting section.

### If something goes wrong
- Errors from the plugin are logged under *View ▸ Panels ▸ Log Messages* (tabs **HCD** and
  **HCD assistant**). Please send that text with any bug report, plus **Copy report**
  from *Set up Python packages…*.
- The setup window says it can't reach pypi.org: on a campus or office network, set the
  proxy in *Settings ▸ Options ▸ Network*, then press **Try again**.
- "Study package not found": reinstall from the release ZIP (it includes the data).
- The *Design with AI* page asks for a community: the assistant works on a community, not
  the whole city (step 2 → *A community*).
- To update, install the new ZIP the same way, then quit and reopen QGIS.
- **Windows: QGIS won't start — "Could not load qgis_app.dll … An Application Control
  policy has blocked this file"**, or the setup window says *Windows blocked* a package.
  Windows is blocking QGIS's files before HCD is involved. On a personal PC this is
  **Smart App Control** (Windows Security ▸ App & browser control ▸ Smart App Control
  settings). It has no per-app exceptions, so QGIS runs only with it **Off**, and the
  change needs a **restart**. If the setting says it is managed by your organization,
  your IT department's policy is blocking QGIS and they need to allow it.
- The setup window says Windows has files open: quit QGIS, open it again, and press
  **Install** before using the plugin.

---

## What works in v0.4.1

| Area | What you can do |
|---|---|
| Wizard (steps 1–8) | Choose Syracuse; study the whole city or a community (census tracts, a preset, or any boundary layer); see data sources and accuracy; set suitability, eligible zoning districts and zone rules; search; review, edit, re-validate and export zones. |
| Design with AI (step 9) | Ask questions about the study area; set a goal ("+10% park area"); have Claude propose park expansions, parks on candidate zones or parcels, and merges; **reshape** any zone or park directly ("pull the Fitch St side in 8 m", "make it 0.3 ha", "split it in two"), with concerns named and one-click Undo; **preview search settings** ("what would a 5 m road setback change?"). You Apply, Reject or **Undo**. |
| Scripts | Every proposal is a QGIS Processing script: read the steps in plain words, run them in QGIS (the result is compared with HCD's shape), save the script with its input data, or copy it. *Save design…* writes the applied design plus a script that rebuilds it. |

**Held back in this version** (decision [0016](docs/decisions/0016-tester-release.md)):
the assistant cannot take private yards or occupied lots (`any_parcel`); the "merge small
zones" rule is off; Design with AI needs a community, not the whole city. The suitability
layer is a **placeholder** until the scoring project's deliverable replaces it. Intel Macs
and Windows on ARM are untested; the setup window's **Copy report** is the quickest way to
send what happened.

**Data sent to Anthropic:** requests include summaries of the study area, including
parcel addresses and owner names from public parcel records.

---

## For developers

### Layout
```
packages/
  hcd-core/     headless Python library: data, zone engine, AI assistant. No QGIS import.
  hcd-qgis/     the QGIS plugin (wizard dock, Design with AI page, scripts).
  hcd-cli/      command line: hcd describe, batch runs.
docs/           architecture, criteria spec, decision records (docs/decisions), user guide
evals/          evaluation cases: design assistant (scripts/run_agent_evals.py), Ask Claude
                (scripts/run_ask_evals.py)
scripts/        setup, data building, QGIS environment checks, terminal chat
data/samples/   sample study packages (not committed — release download)
```
`hcd-core` must stay installable and testable with **no QGIS present** (SOW §5.1); CI
enforces it.

### Working on the plugin
For a code checkout, `scripts/link_plugin.py` (any system: run it from QGIS's Python
console editor) links `packages/hcd-qgis/hcd_qgis` into the QGIS profile — a directory
junction on Windows, a symlink on macOS — so edits apply with *Plugin Reloader*; the
plugin then runs `packages/hcd-core/src` from the same checkout. Python packages come
from the same first-run setup as for testers (`hcd_qgis/deps.py`), into
`<QGIS user folder>/hcd/py3.X/{deps,override}`; the 0.4.0/0.4.1 folders `hcd-deps` /
`hcd-override` beside it are still read. Changes in `hcd-core` need a QGIS restart.

### Releasing
```bash
python scripts/build_plugin_zip.py --samples hcd-sample-data-syracuse.zip   # → dist/hcd_qgis-<version>.zip
```
Pushing a tag does the same in CI (`.github/workflows/release.yml`) and attaches the ZIP
to the GitHub release. The version comes from `packages/hcd-qgis/hcd_qgis/metadata.txt`.

### Tests
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e "packages/hcd-core[dev,agent]" -e packages/hcd-cli
pytest packages/hcd-core/tests packages/hcd-cli/tests -q && ruff check packages/

# the same against the library versions QGIS 3.44 bundles (CI runs macOS's and Windows's)
pip install -c packages/hcd-core/constraints-qgis-3.44.txt -e "packages/hcd-core[dev,agent]"
pip install -c packages/hcd-core/constraints-qgis-3.44-windows.txt -e "packages/hcd-core[dev,agent]"

# plugin tests: need PyQGIS (run with QGIS's Python, or a QGIS install with Python bindings)
QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q
```
`packages/hcd-qgis/tests/test_script_acceptance.py` runs every kind of proposal and
revision through QGIS's own Processing and checks it matches HCD's geometry.

### More
- Plugin internals and the wizard pages: [`packages/hcd-qgis/README.md`](packages/hcd-qgis/README.md)
- Decisions, newest first: [0020](docs/decisions/0020-edit-geometry.md) Claude changes
  shapes itself · [0019](docs/decisions/0019-tabbed-panel-and-questions-on-every-step.md)
  tabbed panel, questions on every step · [0018](docs/decisions/0018-one-zip-first-run-setup.md) one
  ZIP, first-run setup · [0017](docs/decisions/0017-windows-support.md) Windows ·
  [0016](docs/decisions/0016-tester-release.md) tester release ·
  [0015](docs/decisions/0015-qgis-scripts-revisions-settings.md) scripts, revisions,
  settings · [0014](docs/decisions/0014-ai-design-assistant.md) AI design assistant ·
  [all](docs/decisions/)
- Architecture and SOW: [`docs/architecture.md`](docs/architecture.md)
- Secrets live in environment variables or QGIS's auth database only; `.env` is
  gitignored and CI scans for key-shaped strings.

### Licence (proposed, not yet granted)
| Component | Proposed licence |
|---|---|
| `packages/hcd-core` | Apache-2.0 |
| `packages/hcd-qgis` | GPL-2.0-or-later (required by the PyQGIS dependency) |
| `knowledge/` | Separate; curation is the proprietary asset |
