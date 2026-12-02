# Healthy Community Designer

A QGIS plugin that finds land where a new park would help a neighbourhood most and could
realistically be built, and lets a planner refine the result in plain English with an AI
assistant (Claude). Every edit the assistant proposes is drawn by fixed rules, checked
against the same rules as the search, shown as a runnable QGIS script, and applied only
when the planner says so.

**Status: v0.4.0, first tester release (December 2026).** Sample city: Syracuse, NY, with
the Near Westside community preset. macOS on Apple Silicon, QGIS 3.44 LTR.
The step-by-step **user guide** (Word) is in [`docs/user-guide/`](docs/user-guide/).

> **Private repository.** The licence split and IP ownership are not settled yet
> (SOW §5.3, risk R10). Keep this repository private and do not add outside contributors
> until the university's technology transfer office has been consulted.

---

## Quick start (testers)

**You need:** a Mac with Apple Silicon (M1 or later); QGIS **3.44 LTR**; a Claude API key
(`sk-ant-…`); about 15 minutes.

1. **Install QGIS 3.44 LTR** from <https://qgis.org> → Download → macOS → *Long Term
   Release*. Use the official installer, not Homebrew. Open it once so macOS lets it run.

2. **Get the code.** Either
   `git clone https://github.com/23garyd/healthy-community-designer.git ~/healthy-community-designer`
   or, on GitHub, **Code ▸ Download ZIP** and unzip it somewhere permanent (for example
   your home folder). The plugin runs from this folder, so don't delete or move it later.

3. **Add the sample data.** From the repository's **Releases** page, download
   `hcd-sample-data-syracuse.zip` and unzip its files into `data/samples/` inside the code
   folder (you should end up with `data/samples/syracuse_city.gpkg`).

4. **Run the setup script** in Terminal:
   ```bash
   cd ~/healthy-community-designer      # wherever you put the code
   bash scripts/setup_mac.sh
   ```
   It checks QGIS, installs the three Python packages QGIS lacks into QGIS's own folders,
   links the plugin, and checks the sample data. Every line should show a green ✓.

5. **Turn the plugin on.** Quit QGIS completely (⌘Q) and reopen it. *Plugins ▸ Manage and
   Install Plugins ▸ Installed* → tick **Healthy Community Designer**. Open it from
   *Plugins ▸ Healthy Community Designer*.

6. **Add the API key** the first time you reach the last step, *Design with AI*: paste it in
   the box that appears and press *Save key*. QGIS stores it in its encrypted password
   store (it may ask you to create a QGIS master password).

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
- After updating the code (`git pull`), quit and reopen QGIS.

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
layer is a **placeholder** until the scoring project's deliverable replaces it. Windows and
Intel Macs are not supported yet.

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
`scripts/link_qgis_plugin.sh` symlinks the plugin; use the *Plugin Reloader* plugin for
UI changes. Changes in `hcd-core` need a QGIS restart.

### More
- Plugin internals and the wizard pages: [`packages/hcd-qgis/README.md`](packages/hcd-qgis/README.md)
- Decisions, newest first: [0016](docs/decisions/0016-tester-release.md) tester release ·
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
