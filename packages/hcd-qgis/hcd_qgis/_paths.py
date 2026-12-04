"""Where HCD keeps the Python packages QGIS does not bundle (decisions 0005, 0017).

Standard library only: ``__init__`` imports this before anything else, and
``scripts/install_hcd.py`` and ``scripts/qgis_env_check.py`` carry a copy of
:func:`deps_base` because they run without the plugin.

The folders sit in QGIS's own per-user folder, next to ``QGIS3/``:

=========  ==============================================
macOS      ``~/Library/Application Support/QGIS``
Windows    ``%APPDATA%\\QGIS``
Linux      ``$XDG_DATA_HOME/QGIS`` (``~/.local/share/QGIS``)
=========  ==============================================

``HCD_QGIS_DEPS_BASE`` overrides the folder on any system.
"""
from __future__ import annotations

import os
import sys


def deps_base() -> str:
    env = os.environ.get("HCD_QGIS_DEPS_BASE", "").strip()
    if env:
        return env
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/QGIS")
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
        return os.path.join(appdata, "QGIS")
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "QGIS")


def override_dir() -> str:
    """Prepended to ``sys.path``: only packages whose bundled copy is broken."""
    return os.path.join(deps_base(), "hcd-override")


def deps_dir() -> str:
    """Appended to ``sys.path``: packages QGIS lacks; a bundled copy always wins."""
    return os.path.join(deps_base(), "hcd-deps")
