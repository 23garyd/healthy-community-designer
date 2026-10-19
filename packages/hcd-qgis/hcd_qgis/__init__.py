"""Healthy Community Designer — QGIS plugin (GPL-2.0-or-later, decision 0003).

Path setup must run before anything imports ``hcd_core`` (decision 0005):
  * ``hcd-override`` is PREPENDED (only packages QGIS bundles broken),
  * ``hcd-deps`` is APPENDED (bundled packages win),
  * in a dev checkout, ``packages/hcd-core/src`` is prepended so the symlinked plugin
    always runs the core from the same repo.
"""
import os
import sys


def _setup_paths() -> None:
    here = os.path.dirname(os.path.realpath(__file__))           # resolves the symlink
    dev_core = os.path.normpath(os.path.join(here, "..", "..", "hcd-core", "src"))
    if os.path.isdir(dev_core) and dev_core not in sys.path:
        sys.path.insert(0, dev_core)

    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/QGIS")
    else:
        base = os.environ.get("HCD_QGIS_DEPS_BASE", "")
    if base:
        override, deps = os.path.join(base, "hcd-override"), os.path.join(base, "hcd-deps")
        if os.path.isdir(override) and override not in sys.path:
            sys.path.insert(0, override)
        if os.path.isdir(deps) and deps not in sys.path:
            sys.path.append(deps)


_setup_paths()


def classFactory(iface):
    from .plugin import HcdPlugin

    return HcdPlugin(iface)
