"""Healthy Community Designer — QGIS plugin (GPL-2.0-or-later, decision 0003).

Path setup must run before anything imports ``hcd_core`` (decisions 0005, 0017):
  * ``hcd-override`` is PREPENDED (only packages QGIS bundles broken),
  * ``hcd-deps`` is APPENDED (bundled packages win),
  * in a dev checkout, ``packages/hcd-core/src`` is prepended so the linked plugin
    always runs the core from the same repo. The link is a symlink on macOS and a
    directory junction on Windows; ``realpath`` resolves both.
The folders' location per system is in ``_paths.py``.
"""
import os
import sys

from ._paths import deps_dir, override_dir


def _setup_paths() -> None:
    here = os.path.dirname(os.path.realpath(__file__))           # resolves the link
    dev_core = os.path.normpath(os.path.join(here, "..", "..", "hcd-core", "src"))
    if os.path.isdir(dev_core) and dev_core not in sys.path:
        sys.path.insert(0, dev_core)

    override, deps = override_dir(), deps_dir()
    if os.path.isdir(override) and override not in sys.path:
        sys.path.insert(0, override)
    if os.path.isdir(deps) and deps not in sys.path:
        sys.path.append(deps)


_setup_paths()


def classFactory(iface):
    from .plugin import HcdPlugin

    return HcdPlugin(iface)
