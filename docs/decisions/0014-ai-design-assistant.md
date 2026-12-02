# 0014 · AI design assistant: Claude chooses, deterministic code draws, a person applies

**Status:** proposed (for review with Prof. Xun) · **Date:** 2026-11-08 · **Source:** Prof. Xun's
November email and meeting (understand the layer → recommend toward a goal → edit from natural
language). **Relates to:** 0010 (onboarding agent: same loop pattern), 0012 (access measure),
0013 (setbacks, merging).

## Context
Prof. Xun's procedure has three steps:
1. AI understands the land-use layer.
2. AI recommends how to reach a goal (e.g. +10% greenspace), with a person confirming.
3. AI edits the map from natural language.

He asked for proofs of concept that start simple and add complexity. The SOW rule still holds:
the LLM never writes a coordinate.

## Decision
1. **Package `hcd_core.agent`** (headless, no QGIS):
   - `DesignWorkspace`: the study layers, candidate zones and proposals;
   - `ToolRunner`: 16 tools;
   - `DesignAgent`: a hand-written tool-use loop over the Claude Messages API, default
     `claude-sonnet-5-5`.
2. **Claude chooses features and parameters; code builds every geometry.** Operations:
   - `expand_park` (buffer → keep only allowed land → remove buildings + setback and the street
     right-of-way + setback → keep only land touching the park);
   - `new_park` from a candidate zone or from parcels;
   - `merge_zones` (closing across a gap, using allowed land only).

   Every result goes through `validate_zones`. Additions to a park skip the size and shape rules,
   which apply to whole parks.
3. **Nothing is applied by the model.** Proposals stay *pending*. There is no apply tool:
   `DesignAgent.confirm()` is called by the UI when the planner ticks a proposal, and the next
   message tells Claude what was applied. Applied proposals form a separate `design` layer, so
   the study package is never edited.
4. **Land rules** (`land_rule` on every edit):
   - `acquirable` (default; same as the zone search);
   - `public`;
   - `any_parcel` (private yards and lots): only after the user agrees. Proposals list the
     private parcels and any built parcels they use.

   Never across a street, never through a building: the decision 0013 rule, now applied to
   edits too.
5. **Talk tools:**
   - `ask_user` pauses the loop (ambiguous place, private land, unclear goal);
   - `submit_plan` hands the planner a checklist of pending proposals.
6. **Audit:**
   - every request, response and tool call goes to a JSONL session log;
   - `save_design()` writes the GeoPackage plus a replay script of `hcd_core` calls.
     (Superseded by 0015: every proposal now has a runnable QGIS Processing script.)
7. **Prompt caching** on the system prompt + tools and on the conversation tail.
8. **Evals:**
   - `evals/agent_cases.yaml` (16 cases) is scored by `scripts/run_agent_evals.py`;
   - re-run them after any prompt, tool or model change.
9. **Threading:** `send()` is pure Python + network. The plugin runs it in a `QgsTask` and
   touches layers only on the GUI thread (same rule as `tasks.py`).

## Measured (Near Westside, dock defaults, 2026-11-08)
- **Evals:** 16/16 pass on `claude-sonnet-5-5`, prompt 2026-11-08.2 (15/16 on the first run;
  the miss was a wrong expectation in the case, now fixed).
- **Cost:** 2–9 requests per request from the user, 2–35 s. Cached input is about 85% of
  input tokens.
- **+10% goal (target +0.62 ha):** Claude proposed a Creekwalk expansion, a new park on zone
  Z02 and a small expansion, totalling +10.2%. Park area within 400 m per resident goes from
  1.13 to 1.24 ha. After the planner rejected one item, Claude re-planned the shortfall on
  public land only.
- **Finding:** most Near Westside parks are bounded by streets on every side (Skiddy, Lipe Art,
  Ward Bakery). Expansions add little, and the realistic lever is new parks on vacant lots.
- **Finding:** "merge the small Gifford St zones" fails on a building setback, not a street.
  The merge tool now reports what lies in the gap.

## Consequences
- Milestone E (planning assistant) moves ahead of B/C. The loop is shared with the onboarding
  agent (0010), so that work gets cheaper, not more expensive.
- Needs an API key (Dartmouth Research Computing, pending). The key comes from
  `ANTHROPIC_API_KEY` or QGIS's environment settings, never from the repo.
- Parcel owner names are sent to the API inside tool results. They are public records, but
  confirm this with Prof. Xun.
- The provider is Claude. Gemini (used for RoundaboutDesigner) would need only a second
  client behind `DesignAgent._create`.

## Open
- **Should `public` include the open grounds of built public sites** (schools, public housing)?
  It does now, and those proposals are flagged.
- **What does "+10%" mean:** park area in the community (as now), or park area within reach
  (0012)?
- **Should a person be able to allow edits across non-acquirable land in bulk**, or only one
  proposal at a time (now: per proposal, via `any_parcel`)?

## Phase 3: the wizard page (2026-11-08)
Step 9, **Design with AI** (`hcd_qgis/assistant_panel.py`), on the same
`AssistantSession` as the console. It has:
- a chat, where Claude's `ask_user` options become clickable answers;
- a progress line naming the tool being run;
- a *Proposals* checklist (a submitted plan arrives ticked) with **Apply ticked** and
  **Reject ticked**;
- area added, applied and pending, against the goal;
- token use;
- **Save design…**.

Rules:
- **The gate is a hard block in the UI too:** a proposal that fails it has no tick box, so it
  can be rejected but never applied.
- **Navigation is locked while Claude is working** (the wizard's `busy`), so the study area
  cannot change under a running request.
- **A new search or study area starts a new conversation.** The earlier session's
  **HCD design** layer is kept and renamed, not deleted.
- **The assistant reads every zone,** including rejected ones the dock hides with a layer
  filter. It needs those to merge small zones.
- **The key** comes from `ANTHROPIC_API_KEY`, or is pasted once on the page and stored in
  QGIS's encrypted authentication database. QGIS settings hold only that entry's id.

Tests: 8 headless tests drive the page with a scripted Claude. A live run through the real
API ("increase park area by 10%") gave a plan of three new parks: +11.3%, goal met after
**Apply ticked**.
