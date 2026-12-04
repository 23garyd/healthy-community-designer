"""Healthy Community Designer — QGIS plugin (GPL-2.0-or-later, decision 0003).

Path setup must run before anything imports ``hcd_core``:
  * in a dev checkout, ``packages/hcd-core/src`` is prepended so the linked plugin
    always runs the core from the same repo (the link is a symlink on macOS, a directory
    junction on Windows; ``realpath`` resolves both);
  * in the release ZIP, the core ships inside the plugin as ``_core/hcd_core``
    (decision 0018);
  * the side-load folders the first-run setup fills (``deps.py``; decisions 0005, 0017,
    0018): ``override`` PREPENDED (only packages QGIS bundles broken), ``deps`` APPENDED
    (QGIS's own copies win). Their location per system is in ``deps.qgis_user_dir``.
"""
import os
import sys


def _setup_paths() -> None:
    here = os.path.dirname(os.path.realpath(__file__))           # resolves the link
    dev_core = os.path.normpath(os.path.join(here, "..", "..", "hcd-core", "src"))
    vendored = os.path.join(here, "_core")
    for core in (vendored, dev_core):   # dev checkout ends up first
        if os.path.isdir(os.path.join(core, "hcd_core")) and core not in sys.path:
            sys.path.insert(0, core)
    try:
        from . import deps

        deps.add_paths()
    except Exception:  # noqa: BLE001, S110 — never stop QGIS loading the plugin list
        pass


_setup_paths()


def classFactory(iface):
    from .plugin import HcdPlugin

    return HcdPlugin(iface)
