# 0015 · Proposals as QGIS scripts, revising proposals, and search-settings proposals

**Status:** proposed (for review with Prof. Xun) · **Date:** 2026-11-18 · **Extends:** 0014
**Source:** Prof. Xun's November meeting ("the LLM should call a function that writes a QGIS
script"; "QGIS auto-edits from natural-language prompts"; "park setback from road lines").

## Context
After 0014 the assistant could create proposals but not change them, and could not touch
the search settings. Its "QGIS script" (`_replay.py`) was a log of `hcd_core` calls with the
setup commented out: it did not run, hid the GIS steps, and existed only after Save.

## Decision
1. **Every proposal has a runnable QGIS Processing script** (`hcd_core.agent.script`).
   - One fixed template per kind of edit (expand, new park from a zone or from parcels,
     merge, revision). Claude fills in nothing: the template reads the proposal's features
     and parameters. The LLM still never writes code or a coordinate.
   - Steps are standard algorithms only: `native:extractbyexpression`, `native:buffer`,
     `native:difference`, `native:intersection`, `native:dissolve`,
     `native:multiparttosingleparts`, `native:extractbylocation`,
     `native:mergevectorlayers`. Each step has a one-line comment. Streets are derived the
     same way as in the engine: the right-of-way is the land between parcels (0013).
   - Inputs: a small GeoPackage cut to a box around the proposal (work area, parcels with
     their flags, buildings, existing parks, park units, the candidate zones used).
   - Each proposal records the rules in force when it was built (setbacks, smoothing,
     districts), so its script redraws it the same way after the settings change.
   - **Checked without QGIS:** `check_proposal_script` runs the script through a small
     GeoPandas stand-in for `processing.run` and compares it with the engine's polygon.
   - **UI:** *Script…* on the Design with AI page opens the script with that check, plus
     Copy, Save as… and **Run in QGIS** (adds the layer *HCD script · A… *, so QGIS's own
     result can be compared with HCD's on the map).
   - **Save design** now also writes `<name>_qgis.py` + `<name>_inputs.gpkg`, which rebuild
     every applied proposal in QGIS. `_replay.py` stays as the session's call log.
   - Tool `proposal_steps` lets Claude explain the steps behind a proposal.
2. **`revise_proposal`** changes a proposal instead of replacing it:
   - `distance_m` (park expansions: re-grow to a new distance);
   - `remove_parcel_ids`;
   - `setback_from`: keep N m from a **street by name** (its right-of-way in front of the
     parcels addressed on it) or from a park, zone, proposal or parcel;
   - `shrink_m`.

   The result is cleaned and gated like any proposal and replaces the original when applied
   (an applied original stays on the map until then; a pending one that the revision
   passes is set aside at once).
3. **`preview_search_settings`** dry-runs the zone search with other settings (threshold,
   minimum size, road and building setbacks, minimum width) and creates a *settings
   proposal* with zones before vs after. Only the planner applies it. In QGIS, applying
   writes the settings into the wizard and re-runs the search without leaving the page;
   the conversation continues. Pending proposals are re-checked under the new rules and
   Claude is told that zone ids changed.

## Measured (Near Westside, dock defaults, real data, offline)
- **Scripts vs engine:** 10 proposals (expansions, zone and parcel parks, a merge, a shrink
  and a street-setback revision): **0.0 m² difference** for every one. After a settings
  change, the saved design script still reproduces the applied proposals exactly.
- **Settings dry run:** road setback 3 → 5 m: 9 → 6 valid zones, 2.36 → 1.63 ha, in 0.5 s
  (matches the 0013 table).
- **Tests:** 13 new offline tests (131 in hcd-core in total). Two new headless QGIS tests
  run the script with QGIS's real Processing and apply a settings proposal; run them on the
  Mac (`QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q`).
- **Evals:** 4 new cases (revise_shrink, revise_distance, settings_whatif,
  how_was_it_drawn); need a live run with the API key.

## Open
- Should a settings proposal also be able to change the eligible zoning districts or the
  land rule (acquirable / public only)?
- A street is found from the parcel addresses; corner lots can pull a few metres of the
  cross street into "the street in front". Good enough for planning, or use OSM names?

## Fix (2026-11-18): QGIS crashed during chats
- **Crash report:** EXC_BAD_ACCESS in `libproj` (`pj_load_ini` ← `proj_create` ← pyproj
  `CRS.__init__`) on a pooled `QgsTask` thread, right after a tool call.
- **Cause:** the assistant's tools ran on the `QgsTask` worker. pyproj keeps one PROJ
  context per *Python thread state* (a `threading.local`), and QGIS's pooled threads get a
  new thread state for each task, so contexts are created and destroyed under objects
  that still use them. 0015 made this far more likely: the settings dry run and the
  revision tools create many CRS objects on that thread.
- **Fix:** only the network request runs on the worker. Every tool call is handed to the
  GUI thread (`agent_console._GuiCall`, via `DesignAgent(tool_executor=…)`) and the worker
  waits, giving up if its task is cancelled. Tools take milliseconds; a settings dry run
  takes about 0.5 s on a community (≈30 s for the whole city), during which QGIS is busy.
- **Still open:** the dock's own zone search (`DelineateTask`) also runs pyproj on a pooled
  thread, as it has since M2. It has not crashed so far, but it rests on the same pattern.
