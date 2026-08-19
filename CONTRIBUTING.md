# Contributing

**Not yet open to external contributors.** The licence structure is not settled
(SOW §5.3, R10) and adding contributors before it is makes it very hard to change.

## Rules that are not negotiable

1. **`hcd-core` never imports QGIS.** Not `qgis`, not `PyQt`, not `processing`. CI
   enforces this. If you need a QGIS capability in the core, you need an interface in
   the core and an implementation in `hcd-qgis`.
2. **The LLM never emits a coordinate.** Geometry comes from optimisers and geometric
   operations on real data. The agent selects tools, sets parameters, and explains.
3. **Every output geometry carries `positional_accuracy_m`** inherited from its source.
   No exceptions, no defaults, no invented values.
4. **Missing data fails visibly.** An explicit gap notice, never a silent default.
5. **No secrets in the tree.** Environment variables only.

## Spikes

`spikes/` holds time-boxed throwaway experiments. A spike has a README stating the
question, a time box, and the risk it tests. When it answers its question, write a
decision record in `docs/decisions/` and **delete the spike**. Spikes are not allowed
to graduate into packages.
