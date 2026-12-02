# 0016 · First tester release: scripts and revisions you can trust, and what was cut

**Status:** accepted · **Date:** 2026-12-02 · **Extends:** 0014, 0015
**Source:** meeting with Prof. Xun, late November 2026: (1) the scripting tool comes first
and (2) search / re-run / revise second; both must work and be intuitive; (3) get the tool
to a state where everything works, cutting features that have caused errors; (4) put the
code on GitHub with a README and a user guide so Xun and others can test it.

## What was broken
- **"Could not build the script"** (seen on Gary's Mac, 18 Nov; never reproduced off the
  Mac). Cause: QGIS 3.44 bundles **geopandas 1.1.4**, whose `GeoSeries.buffer` passes its
  own `quad_segs`; the script check called it with `quad_segs=` too, so every proposal
  with a buffer step failed — that is almost all of them. Development used geopandas 1.2,
  where the call is fine. Fix: the check calls `shapely.buffer` directly. **CI now also
  tests hcd-core against QGIS 3.44's bundled versions**
  (`packages/hcd-core/constraints-qgis-3.44.txt`).
- **Run in QGIS** depended on QGIS's Processing plugin having been loaded first
  (`qgis.processing.run` is attached by that plugin). Scripts now import Processing and
  call `Processing.initialize()` themselves, so they run from the dialog, the Python
  console or a saved file.
- **Rejecting a revision lost the original.** A revision of a pending proposal set the
  original aside at once; rejecting the revision left neither. Now rejecting it brings the
  original back, and Claude is told.
- **The zone search ran pyproj on QGIS's pooled task threads**, the pattern that crashed
  the assistant (0015). Community searches (≈1 s) now run on the GUI thread; only the
  whole city still searches in the background.
- **The chat was unreadable in QGIS's dark theme** (light text on a white panel).

## What changed for the user
**Scripting tool (priority 1)**
- *Script…* works without selecting a row: it opens the selected proposal, else the
  newest one (the button says which). Double-clicking a row opens it too.
- The dialog has two tabs: **Steps** — every Processing step in plain words, with the
  algorithm name — and **Python script**. A zone park says where the zone's outline comes
  from (the zone search).
- **Run in QGIS** puts the result in a layer group *HCD scripts* (dashed magenta), replaces
  an earlier run of the same script instead of stacking copies, zooms to it, and says in
  the dialog whether QGIS drew the same shape as HCD (area and m² apart).
- **Save as…** writes the script *and a copy of its input GeoPackage* beside it, so the
  saved .py runs on its own (Python Console ▸ Show Editor ▸ Run).

**Search / re-run / revise (priority 2)**
- **Undo** for an applied proposal (back to pending; anything it replaced comes back) and
  for applied search settings (the search re-runs with the settings from before).
- A details box under the proposal list says, for the selected proposal, what it adds,
  whether it passes, what it revises or is revised by, and — for settings — zones and
  hectares before → after and what Apply / Undo will do.
- Revisions are listed as `↳ A1: …`; replaced proposals say by which one.
- Only one set of search settings is in force: applying settings sets earlier applied
  settings aside, so Undo is offered on the current one only.

## Cut from v0.1 (code and tests kept; `HCD_DEV_FEATURES=1` shows them)
| Feature | Why |
|---|---|
| `any_parcel` land rule for the assistant (private yards and lots) | Policy risk; not needed for the demo goals. Claude now has `acquirable` and `public` only. |
| Merge small zones (dock, step 6) | Had no effect on the Syracuse data (0013); default is now off and the control hidden. |
| Design with AI on the **whole city** | Settings dry runs take ≈30 s city-wide and stall QGIS. On the whole city the page starts no session and asks for a community. |

## Verified
- **Acceptance test** (`packages/hcd-qgis/tests/test_script_acceptance.py`): on the real
  Near Westside data, scripts run with QGIS's *own* Processing reproduce HCD's geometry for
  an expansion, every valid zone (9), a parcel park, a merge, and the four revision types
  (distance, shrink, street setback, remove a parcel): 0.0 m² apart.
- Offline: 140 hcd-core tests (also with QGIS 3.44's bundled library versions); 36
  headless QGIS tests (QGIS 3.34 offscreen), including Save as… → run the saved file.
- Live on Gary's Mac (QGIS 3.44, real Claude API): zone park → Script → Run (✓ 0.209 ha);
  revision "5 m back from Fitch St" → Script → Run (✓ 0.202 ha, 15 steps); Apply → Undo;
  withdraw a revision → original pending again; "what would a 5 m road setback change?"
  → Apply (9 → 6 zones) → Undo (6 → 9). No crashes.
- Not re-run this round: the live eval suite (`scripts/run_agent_evals.py`); the cases
  are unchanged and compatible with the cuts.
