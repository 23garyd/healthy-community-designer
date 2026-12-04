# Healthy Community Designer

A QGIS plugin that finds land where a new park would help a neighbourhood most and could
realistically be built, and lets a planner refine the result in plain English with an AI
assistant (Claude). Every edit the assistant proposes is drawn by fixed rules, checked
against the same rules as the search, shown as a runnable QGIS script, and applied only
when the planner says so.

**Status: v0.4.1, tester release (December 2026).** Sample city: Syracuse, NY, with
the Near Westside community preset. Windows 10/11 (64-bit) or a Mac with Apple Silicon,
QGIS 3.44 LTR.
The step-by-step **user guide** (Word) is in [`docs/user-guide/`](docs/user-guide/).

> **Private repository.** The licence split and IP ownership are not settled yet
> (SOW §5.3, risk R10). Keep this repository private and do not add outside contributors
> until the university's technology transfer office has been consulted.

---

## Quick start (testers)

**You need:** a Windows 10/11 PC (64-bit) or a Mac with Apple Silicon (M1 or later);
QGIS **3.44 LTR**; a Claude API key (`sk-ant-…`); an internet connection; about 15
minutes. No administrator rights are needed after QGIS is installed.

### 1. Install QGIS 3.44 LTR
From <https://qgis.org> → **Download** (you can skip the donation) → choose the
**Long Term Release (3.44 LTR)**, not the latest version.
- **Windows:** *Long Term Version for Windows (3.44 LTR)*, an `.msi` file. Run it and
  accept the defaults; Windows asks for permission to install.
- **Mac:** *Long Term Version for macOS (3.44 LTR)*, a `.dmg`. Drag QGIS to
  Applications and open it once so macOS lets it run. Use this installer, not Homebrew.

### 2. Get the code
On GitHub, **Code ▸ Download ZIP** and unzip it somewhere permanent, or
`git clone https://github.com/23garyd/healthy-community-designer.git`.
Good places: `C:\Users\<you>\healthy-community-designer` on Windows, your home folder on
a Mac. Avoid folders synced by OneDrive or iCloud. The plugin runs from this folder, so
don't move or delete it later.

### 3. Add the sample data
From the repository's **Releases** page, download `hcd-sample-data-syracuse.zip` and
unzip its files into `data/samples/` inside the code folder (you should end up with
`data/samples/syracuse_city.gpkg`).

### 4. Run the setup (inside QGIS, same on Windows and Mac)
1. Open QGIS. Close the welcome page if it shows one.
2. **Plugins ▸ Python Console**. In the console panel, click **Show Editor** (the
   notepad icon).
3. In the editor, click **Open Script…** (folder icon) and choose
   `scripts/install_hcd.py` in the code folder.
4. Click **Run Script** (green triangle). It takes about a minute and ends with a
   message box. Every line should start with `[OK]`.

It installs the one Python package QGIS lacks (for Design with AI) into QGIS's own
user folder, links the plugin into your QGIS profile and turns it on, checks the sample
data and checks QGIS's Python. Nothing else on the computer changes. Safe to run again.

*Mac alternative:* `bash scripts/setup_mac.sh` in Terminal does the same.

### 5. Restart QGIS and open the plugin
Quit QGIS completely (Windows: close the window; Mac: ⌘Q) and open it again.
Open **Plugins ▸ Healthy Community Designer**. (If it is not in the menu: *Plugins ▸
Manage and Install Plugins ▸ Installed* → tick **Healthy Community Designer**.)

### 6. Add the API key
The first time you reach the last step, *Design with AI*, paste the key in the box that
appears and press *Save key*. QGIS stores it in its encrypted password store (it may ask
you to create a QGIS master password; remember it).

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
7. Type **"Keep A1 5 m back from Fitch St."** Claude makes a revision, A2. Press **Apply**,
   then **Undo**.
8. Ask **"What would a 5 m road setback change?"**, then **Apply** the settings proposal
   (the search re-runs) and **Undo** it.

The [user guide](docs/user-guide/) explains every page and button, and has a
troubleshooting section.

### If something goes wrong
- Errors from the plugin are logged under *View ▸ Panels ▸ Log Messages* (tabs **HCD** and
  **HCD assistant**). Please send that text with any bug report.
- "Study package not found": the sample data isn't in `data/samples/` (step 3).
- The *Design with AI* page asks for a community: the assistant works on a community, not
  the whole city (step 2 → *A community*).
- After updating the code (`git pull`, or a new ZIP unzipped over the old folder), quit
  and reopen QGIS.
- **Windows: "Could not load qgis_app.dll … An Application Control policy has blocked this
  file"** when QGIS starts. Windows is blocking QGIS itself, before HCD is involved. On a
  personal PC this is usually **Smart App Control** (Windows Security ▸ App & browser
  control ▸ Smart App Control settings); it has no per-app exceptions, so QGIS runs only
  with it Off, and the change needs a restart. The setup script reports the same block
  ("Smart App Control (or an IT policy) blocked pyogrio") if it is still enforcing. If
  the setting says it is managed by your organization, your IT department's policy is
  blocking QGIS and they need to allow it.
- Setup stopped with an `[XX]` line: fix what it says and run `install_hcd.py` again.
  If stuck, send the text from the Python console.

---

## What works in v0.4.0

| Area | What you can do |
|---|---|
| Wizard (steps 1–8) | Choose Syracuse; study the whole city or a community (census tracts, a preset, or any boundary layer); see data sources and accuracy; set suitability, eligible zoning districts and zone rules; search; review, edit, re-validate and export zones. |
| Design with AI (step 9) | Ask questions about the study area; set a goal ("+10% park area"); have Claude propose park expansions, parks on candidate zones or parcels, and merges; **revise** a proposal ("make it smaller", "keep it 5 m off Gifford St", "only 10 m"); **preview search settings** ("what would a 5 m road setback change?"). You Apply, Reject or **Undo**. |
| Scripts | Every proposal is a QGIS Processing script: read the steps in plain words, run them in QGIS (the result is compared with HCD's shape), save the script with its input data, or copy it. *Save design…* writes the applied design plus a script that rebuilds it. |

**Held back in this version** (decision [0016](docs/decisions/0016-tester-release.md)):
the assistant cannot take private yards or occupied lots (`any_parcel`); the "merge small
zones" rule is off; Design with AI needs a community, not the whole city. The suitability
layer is a **placeholder** until the scoring project's deliverable replaces it. Intel Macs
and Windows on ARM are not supported yet (decision [0017](docs/decisions/0017-windows-support.md)).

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
evals/          assistant evaluation cases (scripts/run_agent_evals.py)
scripts/        setup, data building, QGIS environment checks, terminal chat
data/samples/   sample study packages (not committed — release download)
```
`hcd-core` must stay installable and testable with **no QGIS present** (SOW §5.1); CI
enforces it.

### Tests
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e "packages/hcd-core[dev,agent]" -e packages/hcd-cli
pytest packages/hcd-core/tests packages/hcd-cli/tests -q && ruff check packages/

# the same against the library versions QGIS 3.44 bundles (CI runs both)
pip install -c packages/hcd-core/constraints-qgis-3.44.txt -e "packages/hcd-core[dev,agent]"

# plugin tests: need PyQGIS (run with QGIS's Python, or a QGIS install with Python bindings)
QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q
```
`packages/hcd-qgis/tests/test_script_acceptance.py` runs every kind of proposal and
revision through QGIS's own Processing and checks it matches HCD's geometry.

### Dev loop in QGIS
`scripts/install_hcd.py` (any system) or `scripts/link_qgis_plugin.sh` (macOS) links the
plugin into the QGIS profile; use the *Plugin Reloader* plugin for UI changes. Changes in
`hcd-core` need a QGIS restart. Side-loaded packages live in `hcd-deps` / `hcd-override`
under `~/Library/Application Support/QGIS` (macOS) or `%APPDATA%\QGIS` (Windows); see
`packages/hcd-qgis/hcd_qgis/_paths.py`.

### More
- Plugin internals and the wizard pages: [`packages/hcd-qgis/README.md`](packages/hcd-qgis/README.md)
- Decisions, newest first: [0017](docs/decisions/0017-windows-support.md) Windows ·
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
