# 0020 · Claude changes shapes itself: edit_geometry

**Status:** accepted · **Date:** 2026-12-28 · **Changes:** 0014 (nothing applied by the
model), 0016 (land rules for the assistant) · **Extends:** 0015, 0019
**Source:** Prof. Xun wants the AI to change polygon shapes on its own, consistently and
reliably; hand editing is not a priority. Gary, 28 December: as seamless and automatic as
possible; if there is a concern Claude says so in the chat, and makes the edit anyway.

## Decision
1. **Claude never writes coordinates** (unchanged). `describe_shape` reads a zone, proposal
   or park as named **sides** and **corners** with what each borders ("S11, faces south-west,
   75 m, Fitch St"). Claude picks sides and distances; `agent/shape.py` moves them. The same
   request gives the same shape.
2. **Twelve operations**, several per call: move a side or corner, resize to an exact area,
   straighten, fill notches, make a rectangle, shift, rotate, add or remove lots, keep a
   distance from a street, split.
3. **An edit takes effect at once.** No tick, no Apply. The new shape is in *HCD design*, the
   old outline is dashed, and the search's original is no longer drawn. **Undo** is one click
   (or "undo that") and brings back exactly what was there.
4. **Rules do not stop an edit.** It is drawn as asked, and Claude is given the concerns with
   measured values: buildings covered, street right-of-way, setbacks, lots that are not
   available (by address), existing parks, minimum size and width. They also stay on the
   proposal (⚠). Only an edit that cannot be drawn is refused, and then nothing changes.
   *This lets an edit use private or occupied land, which 0016 held back.* Proposals and
   plans (`propose_*`) keep the land rules and still wait for Apply.
5. **Split** gives two to six parks, equal or by shares, with an optional strip for a path.
   The parts are separate shapes afterwards; one Undo joins them again.
6. **Ask on step 8, done on step 9.** A request typed under *Ask Claude* on the results page is
   taken to Design with AI and carried out. The selected zone is what "this" means.
7. **"New conversation" keeps the design.** It used to forget applied proposals.
8. `revise_proposal` now only re-grows a park expansion; every other change is an edit, so
   Claude does not have two ways to do one thing.
9. Each edit has a QGIS script: every step takes away and adds the land worked out for it.

## Limits
- An existing park can be made bigger, not smaller: the design only adds land.
- Sides are those of a shape's largest piece.
- Edits do not change the zones table on step 8. The zone's card says it was reshaped, and
  Export adds a `design` layer.

## Verified
- 7,656 side moves on the 90 Near Westside zones (as drawn and straightened): no invalid
  shape, and repeating a move gave the identical shape. 1,452 splits: shares exact, nothing
  lost, no overlaps.
- The first version left thin spikes that the validation gate passed. Fixed and tested.
- QGIS's own Processing redraws moves, resizes, turns and splits.
- The full flow in QGIS 3.44.14 on Linux with scripted replies.
- **Not yet run:** the live evals (`scripts/run_agent_evals.py`, 30 cases, 10 of them new;
  use `--repeat 3` for consistency), and QGIS on Windows and macOS.
