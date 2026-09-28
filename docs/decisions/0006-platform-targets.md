# 0006 · Platform targets: QGIS 3.44 LTR now, 4.2 LTR forward; Python 3.12

**Status:** accepted · **Date:** 2026-09-28 · **Supersedes:** SOW §8 M0 "QGIS 3.34 LTR + Python 3.11"

## Context
The SOW was written against QGIS 3.34 LTR, which is end-of-life. 3.44 "Solothurn" is
the current LTR and the last of the 3.x line; 4.x moves to Qt6. Spike 002 (decision
0005) showed the macOS build that matters is the **official 3.44 LTR DMG** — it bundles
Python 3.12 and GDAL 3.13 — while an older "PR" build labelled 3.42 carried Python 3.9 /
GDAL 3.3, too old for the stack.

## Decision
| | Target |
|---|---|
| QGIS, primary | **3.44 LTR**, official installers (macOS DMG from qgis.org; OSGeo4W on Windows) |
| QGIS, forward-compat | **4.2 LTR** (Qt6) — plugin code must run on both |
| Python | **3.12** — `environment.yml`, `hcd-core` `requires-python >=3.12`, ruff `py312` |
| CI | `hcd-core` tested on 3.12 (= QGIS 3.44) and 3.13 (headroom for 4.x) |
| `metadata.txt` | `qgisMinimumVersion=3.44`, `qgisMaximumVersion=4.99`, `supportsQt6=True` |

Qt5/Qt6 portability rules for `hcd-qgis` (from the spike's `hcd_hello`):
- import Qt only via `qgis.PyQt.*`, never `PyQt5`/`PyQt6` directly;
- `QAction`: `try: from qgis.PyQt.QtGui import QAction` / `except ImportError: from qgis.PyQt.QtWidgets import QAction`;
- fully-scoped enums only (`Qt.DockWidgetArea.RightDockWidgetArea`, not `Qt.RightDockWidgetArea`).

## Consequences
- Onboarding docs name the official LTR installer explicitly.
- Before M3: re-run `scripts/qgis_env_check.py` on 4.2 LTR and on Windows/OSGeo4W;
  results go to `docs/decisions/evidence/` and may amend 0005.
- `hcd-core` may use 3.12 syntax; nothing newer until QGIS bundles it.
