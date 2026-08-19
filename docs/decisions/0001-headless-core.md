# 0001 · hcd-core has no QGIS dependency

**Status:** accepted · **Date:** 2026-08 · **Source:** SOW §5.1

## Context
RoundaboutDesigner was locked to the ArcGIS SDK, which is why it is being rewritten.
QGIS is the right platform for the mission — NGOs cannot buy ArcGIS licences — but
adopting it carelessly trades one lock-in for another.

## Decision
All logic lives in `packages/hcd-core`, a pure-Python library with no PyQGIS import.
QGIS is one front end; CLI and a future web app are others. `pip install hcd-core` must
work and its tests must pass with no QGIS present.

## Enforcement
CI job `headless-core`: a static grep over `packages/hcd-core/src` plus a runtime guard
test. Not advisory.

## Consequence
Anything needing QGIS gets an interface in the core and an implementation in
`hcd-qgis`. This costs a little indirection now and saves the third rewrite later.
