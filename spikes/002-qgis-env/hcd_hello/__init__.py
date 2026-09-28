"""hcd_hello — Spike 002 throwaway plugin. Not the seed of hcd-qgis."""
import os
import sys

_QGIS_SUPPORT = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "QGIS")

# hcd-deps: packages QGIS doesn't bundle (pulp, anthropic, pandana, ...).
# APPENDED, so QGIS's bundled numpy/pandas/GDAL always win over pip's copies.
HCD_DEPS = os.path.join(_QGIS_SUPPORT, "hcd-deps")

# hcd-override: the few packages whose BUNDLED copy is broken and must lose.
# PREPENDED. Keep it tiny — today only the pydantic/pydantic-core pair, because
# QGIS 3.44.14 ships pydantic 2.13.4 with a mismatched pydantic-core 2.48.0.
HCD_OVERRIDE = os.path.join(_QGIS_SUPPORT, "hcd-override")

if os.path.isdir(HCD_OVERRIDE) and HCD_OVERRIDE not in sys.path:
    sys.path.insert(0, HCD_OVERRIDE)
if os.path.isdir(HCD_DEPS) and HCD_DEPS not in sys.path:
    sys.path.append(HCD_DEPS)


def classFactory(iface):  # noqa: N802  (QGIS entry point name)
    from .plugin import HcdHelloPlugin
    return HcdHelloPlugin(iface)
