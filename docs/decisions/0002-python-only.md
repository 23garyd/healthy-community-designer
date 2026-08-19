# 0002 · Python only; no C# component

**Status:** accepted · **Date:** 2026-08 · **Source:** SOW §5.2

## Context
C# is genuinely 10–50× faster than interpreted Python for hand-written tight loops, and
RoundaboutDesigner had real examples. But idiomatic scientific Python does not write
tight loops — it vectorises into NumPy and Shapely 2.0 / GEOS, which are compiled C++.
The RoundaboutDesigner bottleneck was the absence of a spatial index, which is an
algorithmic problem, not a language one.

## Decision
Write everything in Python, vectorised, with proper spatial indexing. Profile against
real study areas. If a specific hot path is still bottlenecked after vectorisation, drop
*that function* to Numba, Cython, or Rust via PyO3. Do not maintain a C# component.

## Consequence
A polyglot codebase at this team size costs more in build complexity, deployment
friction, and context-switching than it could plausibly save in compute. Recorded here
so the decision is not relitigated mid-build.
