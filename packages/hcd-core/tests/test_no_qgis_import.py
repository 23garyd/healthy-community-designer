"""Runtime guard for the headless-core rule (SOW §5.1, decision 0001).

Importing hcd_core must not pull in QGIS, PyQt, or the QGIS processing module —
directly or transitively. If this fails, the core has acquired a GUI dependency and
`pip install hcd-core` no longer works for a CLI or web deployment.
"""
import subprocess
import sys

FORBIDDEN = ("qgis", "PyQt5", "PyQt6", "processing")


def test_import_pulls_in_no_qgis():
    code = (
        "import sys, hcd_core, hcd_core.describe, hcd_core.data.providers;"
        "bad=[m for m in sys.modules if m.split('.')[0] in "
        f"{FORBIDDEN!r}];"
        "print(','.join(sorted(bad)))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "", f"hcd_core transitively imported QGIS modules: {out}"
