# 0010 · A Gemini data-onboarding agent sets up new cities; deterministic code does the work

**Status:** proposed (for review with Prof. Xun) · **Date:** 2026-10-19 · **Amends:** SOW v0.1 §4.5, §8

## Context
Making Syracuse correct took far more effort on data than on geometry:
- locating the ReZone zoning service;
- OSM missing about 40% of official parks;
- the land bank (GSPDC) not being recognised as public;
- a bank matching the public-owner rule ("USA");
- duplicate park polygons after merging;
- whether reservoir grounds count as parks.

Every new city will raise the same class of questions. The tool is meant to run on any city (0009).

## Decision
1. Each city is described by a **city profile**: sources (URL, publisher, as-of date, licence), zoning-code → standard-class table, local public agencies, open-space inclusion choices, user answers, and the quality report. A deterministic loader builds the study package from the profile. No agent is needed at load time.
2. A **data-onboarding agent** (Gemini first, behind the provider interface) drafts profiles. It:
   - searches for and inspects sources;
   - runs providers and the `hcd_core.data.quality` checks;
   - asks the user only for judgement calls.

   It never invents sources or values, never edits data by hand, never skips a failed check, and never approves its own profile.
3. Tools:
   - discovery: `search_data_sources`, `inspect_service`, `sample_records` / `distinct_values`, `check_overlap`;
   - pipeline: `run_provider`, `run_quality_check`;
   - review: `propose_mapping`, `ask_user`, `write_city_profile`, which saves drafts only.
4. Order of work: profile format + live loader (milestone B) **before** the agent (C).

## Consequences
- Adding a city becomes a reviewed onboarding session, not a code change.
- Profiles make every data choice auditable and reproducible.
- The same tool loop and chat panel can later host the planning assistant (milestone E).
- Needs secrets handling for the Gemini and Census keys (local config or keyring), a step/token budget per onboarding, and background execution, since buildings take about 8 minutes per city.

See `claude/SOW_v0.2_ZoneDesigner.md` §4 in the project for the full design.
