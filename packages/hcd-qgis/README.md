# hcd-qgis

QGIS plugin: UI, map integration, layer management, editing-tool execution. A thin
adapter over `hcd-core` — **no logic lives here**.

GPL-2.0-or-later, because it imports PyQGIS (see
[decision 0003](../../docs/decisions/0003-license-split.md)).

Chris's agentic editing work lands in `bridge/editing.py`, sitting *behind* the
validation gate:

```
DesignProposal (core) → validation gate → editing bridge (QGIS)
                              ↓
                     rejects invalid geometry
                     before it reaches the map
```

Empty scaffold. Build starts at M3.
