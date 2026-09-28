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

Before writing code here, read:
- [decision 0006](../../docs/decisions/0006-platform-targets.md) — QGIS 3.44 + 4.2, Qt5/Qt6 portability rules;
- [decision 0005](../../docs/decisions/0005-qgis-python-deps.md) — how non-bundled deps are
  side-loaded (`hcd-override` prepended, `hcd-deps` appended to `sys.path`). The plugin's
  `__init__.py` must set those paths before importing `hcd_core`.
