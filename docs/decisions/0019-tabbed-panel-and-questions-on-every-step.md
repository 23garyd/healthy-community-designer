# 0019 · The panel is a tab beside Layers, and Claude answers questions on every step

**Status:** accepted · **Date:** 2026-12-27 · **Extends:** 0011, 0014
**Source:** Prof. Xun's feedback after testing 0.4.2 on Windows: (1) a bigger interface, but
the map must not shrink; (2) one column whose tabs, at the bottom, switch between QGIS's
tools and ours; (3) AI questions and answers on every step where the user has to think,
step 8 above all. His request for AI shape editing is separate and not covered here.

## Decision
1. **HCD joins QGIS's left column as a tab** (`placement.py`), instead of adding a column on
   the right. QGIS starts with Browser above Layers; the column is made into one stack
   (Layers · Browser · Healthy Community Designer) so the panel gets its full height.
   It opens at 520 px, at most 40% of the window; a width the user drags it to is kept.
   Closing HCD gives the column its earlier width back.
2. **A hidden tab is not a closed panel.** Qt reports both as "not visible". The toolbar
   button used to be wired straight to that signal, so clicking another tab would have
   closed HCD. The button now shows whether HCD is in front, and brings it there.
3. **Larger text:** notes 11 → 12 px, titles 15 → 18 px, step numbers 20 → 24 px.
4. **Ask Claude under steps 1–8** (`ask_panel.py`, `hcd_core/agent/ask.py`): two or three
   questions to click per step, or type one. Step 9 keeps its own chat.
   - **One request, no tools, no edits.** It cannot change a setting or the map.
   - Claude may use only a hand-written guide to the nine steps and the **state of the page
     at the moment of asking** (`step_state.py`): settings and which differ from the
     defaults, why Next is blocked, tracts, districts with parcel counts, how much land
     each suitability threshold leaves, and on step 8 the results, the zones with the rules
     they failed, and the selected zone with its parcels.
   - It must not predict exact results of a change; it says how to check instead.
   - On step 8 the offered questions follow the selected zone.
   - Each step keeps its own thread; a new search clears step 8's.
   - **Owners' names are not sent** here (step 9 still sends them, 0014).
   - The API key can now be entered on any step.

## Measured (QGIS 3.44.14, Linux; panel / map width in px, HCD open)
| Window | 0.4.2 panel | 0.4.2 map | Now panel | Now map |
|---|---|---|---|---|
| 1280 × 720 | 360 | 614 | 512 | 762 |
| 1600 × 950 | 360 | 934 | 520 | 1074 |
| 1920 × 1080 | 360 | 1254 | 520 | 1394 |

The map is still narrower than with HCD closed (1300 px at 1600 × 950). Popping the panel
out onto a second screen leaves the map its full width.

## Verified
- 7 new hcd-core tests; 13 new headless plugin tests, including a walk through all eight
  steps with a scripted Claude, and the tab logic in a real `QMainWindow`.
- The same walk in the full QGIS application, at two window sizes.
- **Not yet run:** the live questions (`scripts/run_ask_evals.py`, 15 cases) — needs the API
  key — and QGIS on Windows and macOS.

## Consequences
- Layers and HCD are not visible at the same time unless one is popped out.
- The first time HCD opens, the user's Browser and Layers panels become tabs.
- Every question is one API request on the shared key.
